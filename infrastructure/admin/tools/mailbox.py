"""Явные пакеты почты между чат-проектами без чтения чужого журнала. Теги: журнал, архитектура

send --from CHAT --to PROJECT/CHAT --kind task --subject TEXT --body-file FILE
export --to PROJECT --output local/package.json
import --input local/package.json
inbox --chat CHAT; read UUID --chat CHAT; reply UUID --chat CHAT --kind result --body-file FILE
Схема SQLite не меняется. Конверты в собственном index/mail, транспорт — передача файла.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "infrastructure/deploy/tools"))
from storage_io import atomic_write
from save_lock import SaveLock

KINDS = {"info", "task", "accepted", "result", "error", "delivery"}
MAX_BYTES = 4 * 1024 * 1024
MAX_BODY = 64 * 1024


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value) or value in (".", ".."):
        raise ValueError("неверное имя проекта/чата")
    return value


def address(value):
    if not isinstance(value, str) or value.count("/") != 1:
        raise ValueError("адрес: project/chat")
    return tuple(identifier(x) for x in value.split("/"))


def uid(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("нужен канонический UUID")
    return value


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def seal(value):
    return {**value, "sha256": hashlib.sha256(canonical(value).encode()).hexdigest()}


def receipt_for(message):
    # at — время подтверждаемого сообщения: одинаковый receipt на двух офлайн-машинах.
    return seal({"version": 1, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, message["id"] + "/" + message["to"])),
        "at": message["at"], "from": message["to"], "to": message["from"], "kind": "delivery",
        "subject": "Доставлено: " + message["subject"][:480], "body": message["sha256"],
        "threadId": message["threadId"], "replyTo": message["id"]})


def validate(value):
    fields = {"version", "id", "at", "from", "to", "kind", "subject", "body", "threadId", "replyTo", "sha256"}
    if not isinstance(value, dict) or set(value) != fields or value["version"] != 1:
        raise ValueError("неизвестный конверт")
    for k in ("id", "threadId"):
        uid(value[k])
    if value["replyTo"] is not None:
        uid(value["replyTo"])
    address(value["from"])
    address(value["to"])
    if value["kind"] not in KINDS:
        raise ValueError("неизвестный вид письма")
    if not isinstance(value["subject"], str) or len(value["subject"]) > 500 or not isinstance(value["body"], str) or len(value["body"].encode()) > MAX_BODY:
        raise ValueError("письмо превышает лимит темы/тела")
    if not isinstance(value["at"], str):
        raise ValueError("время письма — строка ISO UTC")
    stamp = datetime.fromisoformat(value["at"].replace("Z", "+00:00"))
    if stamp.utcoffset() != timezone.utc.utcoffset(stamp):
        raise ValueError("время письма должно быть UTC")
    unsigned = {k: v for k, v in value.items() if k != "sha256"}
    if seal(unsigned)["sha256"] != value["sha256"]:
        raise ValueError("не совпал SHA-256 письма")
    if value["replyTo"] is None and value["threadId"] != value["id"]:
        raise ValueError("первое письмо — корень переписки")
    return value


class Mailbox:
    def __init__(self, journal, local, project):
        self.journal = Path(journal).resolve()
        self.base, self.local, self.project = self.journal / "index/mail", Path(local), identifier(project)

    def confined(self, path):
        if not path.resolve().is_relative_to(self.journal):
            raise ValueError("ссылка почты ведёт за пределы собственного журнала")
        return path

    def files(self, box):
        folder = self.confined(self.base / box)
        return [self.confined(p) for p in sorted(folder.glob("*.json"))]

    def lock(self):
        return SaveLock(self.local / "save.lock")

    def path(self, box, message_id):
        return self.confined(self.base / box / (uid(message_id) + ".json"))

    def load(self, message_id):
        found = []
        for box in ("inbox", "outbox"):
            p = self.path(box, message_id)
            if p.exists():
                found.append(validate(json.loads(p.read_text(encoding="utf-8"))))
        if not found or any(v != found[0] for v in found):
            raise ValueError("нет письма или конфликт id")
        return found[0]

    def put(self, box, message):
        path = self.path(box, message["id"])
        if path.exists():
            if validate(json.loads(path.read_text(encoding="utf-8"))) != message:
                raise ValueError("конфликт UUID: " + message["id"])
            return False
        atomic_write(path, json.dumps(message, ensure_ascii=False, indent=2) + "\n")
        return True

    def send(self, chat, target, kind, subject, body, parent_id=None):
        if kind == "delivery":
            raise ValueError("delivery создаётся только импортом")
        sender = self.project + "/" + identifier(chat)
        address(target)
        with self.lock():
            parent = self.load(parent_id) if parent_id else None
            if parent:
                if sender not in (parent["from"], parent["to"]) or parent["kind"] == "delivery":
                    raise ValueError("ответ разрешён участнику обычного письма")
                other = parent["from"] if sender == parent["to"] else parent["to"]
                if target != other:
                    raise ValueError("ответ адресуется второму участнику")
            message_id = str(uuid.uuid4())
            message = validate(seal({"version": 1, "id": message_id, "at": datetime.now(timezone.utc).isoformat(),
                "from": sender, "to": target, "kind": kind, "subject": subject, "body": body,
                "threadId": parent["threadId"] if parent else message_id, "replyTo": parent_id}))
            self.put("outbox", message)
            return message

    def export(self, target, message_ids=None):
        identifier(target)
        selected = {uid(x) for x in message_ids} if message_ids else None
        messages = []
        with self.lock():
            for path in self.files("outbox"):
                message = validate(json.loads(path.read_text(encoding="utf-8")))
                if address(message["from"])[0] != self.project:
                    raise ValueError("чужой отправитель в собственном outbox")
                if address(message["to"])[0] == target and (selected is None or message["id"] in selected):
                    messages.append(message)
        if selected is not None and {m["id"] for m in messages} != selected:
            raise ValueError("выбранные письма не найдены или адресованы другому проекту")
        package = {"version": 1, "fromProject": self.project, "toProject": target, "messages": messages}
        if len(canonical(package).encode()) > MAX_BYTES:
            raise ValueError("пакет превышает 4 MiB; сократить переписку")
        return package

    def import_package(self, package):
        if not isinstance(package, dict) or set(package) != {"version", "fromProject", "toProject", "messages"} or package["version"] != 1:
            raise ValueError("неизвестный пакет")
        if len(canonical(package).encode()) > MAX_BYTES or not isinstance(package["messages"], list):
            raise ValueError("слишком большой или неверный пакет")
        origin = identifier(package["fromProject"])
        if package["toProject"] != self.project:
            raise ValueError("пакет адресован другому проекту")
        pending = {}
        for message in package["messages"]:
            validate(message)
            if address(message["from"])[0] != origin or address(message["to"])[0] != self.project:
                raise ValueError("адрес письма расходится с пакетом")
            if message["id"] in pending and pending[message["id"]] != message:
                raise ValueError("конфликт UUID внутри пакета")
            pending[message["id"]] = message
        imported = 0
        with self.lock():
            writes = []
            for message in pending.values():
                writes.append(("inbox", message))
                if message["kind"] != "delivery":
                    writes.append(("outbox", validate(receipt_for(message))))
                else:
                    original = self.load(message["replyTo"])
                    if original["kind"] == "delivery" or receipt_for(original) != message:
                        raise ValueError("delivery не подтверждает исходное письмо")
            # Проверяем ВСЕ конфликты до первой записи. После сбоя ОС повтор импорта безопасен.
            for box, message in writes:
                for existing_box in ("inbox", "outbox"):
                    path = self.path(existing_box, message["id"])
                    if path.exists() and validate(json.loads(path.read_text(encoding="utf-8"))) != message:
                        raise ValueError("конфликт UUID: " + message["id"])
            for box, message in writes:
                added = self.put(box, message)
                imported += int(added and box == "inbox")
        return imported

    def inbox(self, chat):
        target = self.project + "/" + identifier(chat)
        result = []
        for path in self.files("inbox"):
            message = validate(json.loads(path.read_text(encoding="utf-8")))
            if message["to"] == target:
                marker = self.confined(self.base / "reads" / chat / (message["id"] + ".json"))
                result.append({**message, "read": marker.exists()})
        return result

    def mark_read(self, message_id, chat):
        with self.lock():
            message = self.load(message_id)
            if message["to"] != self.project + "/" + identifier(chat):
                raise ValueError("читать может только получатель")
            atomic_write(self.confined(self.base / "reads" / chat / (uid(message_id) + ".json")),
                         json.dumps({"messageId": message_id, "chat": chat, "at": datetime.now(timezone.utc).isoformat()}) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    send = sub.add_parser("send")
    send.add_argument("--from", dest="chat", required=True)
    send.add_argument("--to", required=True)
    send.add_argument("--kind", choices=sorted(KINDS - {"delivery"}), default="info")
    send.add_argument("--subject", required=True)
    send.add_argument("--body-file", required=True, type=Path)
    reply = sub.add_parser("reply")
    reply.add_argument("id")
    reply.add_argument("--chat", required=True)
    reply.add_argument("--kind", choices=sorted(KINDS - {"delivery"}), required=True)
    reply.add_argument("--body-file", required=True, type=Path)
    export = sub.add_parser("export")
    export.add_argument("--to", required=True)
    export.add_argument("--output", required=True, type=Path)
    export.add_argument("--id", action="append", help="выбрать письма; повторять для частей большого ящика")
    imp = sub.add_parser("import")
    imp.add_argument("--input", required=True, type=Path)
    inbox = sub.add_parser("inbox")
    inbox.add_argument("--chat", required=True)
    read = sub.add_parser("read")
    read.add_argument("id")
    read.add_argument("--chat", required=True)
    args = ap.parse_args()
    try:
        from paths import P
        box = Mailbox(P.repo_project, P.local, P.project_id)
        if args.action == "send":
            result = box.send(args.chat, args.to, args.kind, args.subject, args.body_file.read_text(encoding="utf-8-sig"))
        elif args.action == "reply":
            parent = box.load(args.id)
            sender = box.project + "/" + identifier(args.chat)
            target = parent["from"] if sender == parent["to"] else parent["to"]
            result = box.send(args.chat, target, args.kind, parent["subject"], args.body_file.read_text(encoding="utf-8-sig"), args.id)
        elif args.action == "export":
            target = args.output.resolve()
            if not target.is_relative_to(P.local.resolve()) or target.exists():
                raise ValueError("новый пакет экспортируется в local")
            result = box.export(args.to, args.id)
            atomic_write(target, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            result = {"output": str(target), "messages": len(result["messages"])}
        elif args.action == "import":
            if args.input.stat().st_size > MAX_BYTES:
                raise ValueError("пакет превышает 4 MiB")
            result = {"imported": box.import_package(json.loads(args.input.read_text(encoding="utf-8-sig")))}
        elif args.action == "read":
            box.mark_read(args.id, args.chat)
            result = {"read": args.id}
        else:
            result = box.inbox(args.chat)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
