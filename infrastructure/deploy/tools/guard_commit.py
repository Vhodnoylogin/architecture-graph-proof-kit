"""Check the staged tree, own journal and database export before committing."""
from __future__ import annotations
import json
from pathlib import Path
import re
import subprocess
import sys

from layout import COMMON as LAYOUT_COMMON, ROOT_FILES
from architecture_scope import require
COMMON = set(LAYOUT_COMMON)

def run(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True)

def reject(reason, paths=()):
    print("коммит отклонён: " + reason)
    for path in list(paths)[:20]:
        print(path)
    return 1

def check_package_paths(own, paths, projected):
    from package_runtime import LOCK, belongs, extension_pin_path

    prefix = f"projects/{own}/"
    for path in paths:
        if path == extension_pin_path(own) or path == LOCK:
            raise ValueError(f"Change package pins through the architecture installer: {path}")
        if path in projected or belongs(path, own):
            raise ValueError(f"Version this file in the package source repository: {path}")
        if not path.startswith(prefix):
            raise ValueError(f"A package-backed journal saves only its own data: {path}")


def check(repo):
    repo = Path(repo)
    from package_runtime import runtime_active, verify_projection

    try:
        package_mode = runtime_active(repo)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return reject(str(error))
    renames = ("--no-renames",) if package_mode else ()
    staged = run(repo, "diff", "--cached", *renames, "--name-only", "-z").stdout.decode("utf-8").split("\0")
    staged = [p for p in staged if p]
    branch = run(repo, "symbolic-ref", "--short", "-q", "HEAD").stdout.decode().strip()
    own = branch.split("/", 1)[1] if branch.startswith(("projects/", "requests/")) else ""
    cfg_path = repo.parent / "local/paths.json"
    if not own and cfg_path.exists():
        own = json.loads(cfg_path.read_text(encoding="utf-8-sig")).get("projectId", "")
    if package_mode:
        try:
            if not own or branch != f"projects/{own}":
                raise ValueError("Save a package-backed journal on its canonical projects/<id> branch")
            check_package_paths(own, staged, verify_projection(repo, own, core_only=True))
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            return reject(str(error))
    main = next((ref for ref in ("origin/main", "main") if run(repo, "rev-parse", "-q", "--verify", ref).returncode == 0), "")
    for path in staged:
        parts = path.split("/")
        top = parts[0]
        if top in {"local", "dev", "store"} or "local" in parts or "settings.local.json" in parts:
            return reject("локальные данные не версионируются", [path])
        if top in COMMON:
            staged_blob = run(repo, "rev-parse", "-q", "--verify", ":" + path)
            if path.startswith(".github/workflows/") and staged_blob.returncode == 0:
                return reject("удалённые запуски запрещены: выполняйте проверки локально", [path])
            main_blob = run(repo, "rev-parse", "-q", "--verify", main + ":" + path) if main else None
            incoming = bool(main_blob and ((staged_blob.returncode == main_blob.returncode == 0 and staged_blob.stdout == main_blob.stdout) or (staged_blob.returncode != 0 and main_blob.returncode != 0)))
            if not incoming:
                try:
                    require(repo)
                except ValueError as exc:
                    return reject(str(exc), [path])
            if top in ROOT_FILES and len(parts) != 1:
                return reject("входная карта должна быть файлом в корне", [path])
            continue
        if top == ".agents" and not run(repo, "ls-files", "--cached", "--", top).stdout:
            try:
                require(repo)
            except ValueError as exc:
                return reject(str(exc), [path])
            continue
        # Deleting an obsolete root is valid; writing to it is not.
        if top != "projects":
            if not run(repo, "ls-files", "--cached", "--", top).stdout and (top in {"admin", "deploy"} or top == own):
                continue
            return reject("допустимы только входные карты, infrastructure и projects/<id>", [path])
        if len(parts) < 3 or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", parts[1]):
            return reject("неверный путь журнала projects/<id>", [path])
        pid = parts[1]
        exists = run(repo, "ls-files", "--cached", "--", "projects/" + pid).stdout
        maps = run(repo, "ls-files", "--cached", "--", "projects/" + pid + "/AI.md", "projects/" + pid + "/CLAUDE.md").stdout
        if exists and not maps:
            return reject("журнал должен иметь собственную карту AI.md или CLAUDE.md", [path])
        if pid != own:
            staged_blob = run(repo, "rev-parse", "-q", "--verify", ":" + path).stdout
            main_blob = run(repo, "rev-parse", "-q", "--verify", main + ":" + path).stdout if main else b""
            if not main_blob or staged_blob != main_blob:
                return reject("правка журнала чужого проекта; свой: " + (own or "не определён"), [path])
    if own:
        from product_authority import preserve

        try:
            preserve(repo, own, staged)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            return reject("Invalid owner requirements baseline", [str(error)])
    added = run(repo, "diff", "--cached", "--name-only", "--diff-filter=AR", "-z").stdout.decode("utf-8").split("\0")
    for path in added:
        if any(ord(c) < 32 or ord(c) > 126 for c in path):
            return reject("имена файлов и папок — латиница", [path])
    from dolt_project import CONTRACT, STORAGE, POINTER, DESCRIPTOR, DIRECT_DESCRIPTOR, ProjectStore
    storage = f"projects/{own}/{STORAGE}"
    record_prefix = f"projects/{own}/knowledge/product-changes/"
    records = [path for path in staged if path.startswith(record_prefix)]
    checks_prefix = f"projects/{own}/knowledge/product-checks/"
    checks = [path for path in staged if path.startswith(checks_prefix)]
    if own and f"projects/{own}/knowledge/product-controls.json" in staged:
        from product_controls import preserve_policy

        try:
            preserve_policy(repo, own)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            return reject("Invalid product control policy", [str(error)])
    mode = run(repo, "show", ":" + storage) if own else None
    if (records or checks) and (not mode or mode.returncode):
        return reject("Product change and check records require the direct Dolt graph", records + checks)
    if mode and mode.returncode and run(repo, "cat-file", "-e", "HEAD:" + storage).returncode == 0:
        return reject("нельзя удалить дескриптор действующего Dolt", [storage])
    if mode and mode.returncode == 0:
        try:
            staged_mode = json.loads(mode.stdout)
            if staged_mode not in (DESCRIPTOR, DIRECT_DESCRIPTOR):
                raise ValueError("неизвестная версия хранилища")
            contract = f"projects/{own}/{CONTRACT}"
            if run(repo, "diff", "--cached", "--quiet", "--", contract).returncode:
                raise ValueError("изменение контракта Dolt требует отдельной миграции схемы")
            pointer = f"projects/{own}/{POINTER}"
            committed_pointer = run(repo, "show", ":" + pointer) if package_mode or checks or pointer in staged else None
            if committed_pointer and committed_pointer.returncode:
                return reject("нельзя удалить закреплённый коммит Dolt", [pointer])
            store = ProjectStore(repo, own)
            if store.direct != (staged_mode == DIRECT_DESCRIPTOR):
                raise ValueError("режим хранилища в индексе Git отличается от рабочего")
            from scoped_save import RETAINED_CONFIG, check_retained_commit
            declaration = run(repo, 'config', '--show-scope', '--get', RETAINED_CONFIG)
            if declaration.returncode == 0 and declaration.stdout.startswith(b'command\t'):
                reviewed = declaration.stdout.partition(b'\t')[2].decode('ascii').strip()
                check_retained_commit(repo,own,store,staged,reviewed,run)
            else:
                if staged != [pointer]:
                    store.check()
                if committed_pointer:
                    store.check(pointer=committed_pointer.stdout.decode('utf-8'))
            if store.direct and pointer in staged and committed_pointer is not None:
                from dolt_project import checkpoint
                from product_development import check_pin_checkpoint

                former = run(repo, 'show', 'HEAD:' + pointer)
                previous = (store.native.graph_snapshot(checkpoint(former.stdout.decode('utf-8')))
                            if former.returncode == 0 else ([], []))
                current = store.native.graph_snapshot(checkpoint(committed_pointer.stdout.decode('utf-8')))

                def staged_adoption_file(path):
                    blob = run(repo, 'show', ':' + path)
                    if blob.returncode:
                        raise ValueError(f'Save the exact dependency adoption input: {path}')
                    return blob.stdout

                check_pin_checkpoint(repo, own, previous, current, records, read=staged_adoption_file)
            if records:
                if not store.direct:
                    raise ValueError("Product change records require the direct Dolt graph")
                for path in records:
                    if run(repo, "cat-file", "-e", "HEAD:" + path).returncode == 0:
                        raise ValueError(f"Product change records are append-only: {path}")
                    blob = run(repo, "show", ":" + path)
                    if blob.returncode or blob.stdout != (repo / path).read_bytes():
                        raise ValueError(f"Product change record differs from the staged file: {path}")
                from dolt_project import checkpoint
                from product_development import check_execution_receipts, check_records, read_record, record_files
                pinned = run(repo, "show", ":" + pointer)
                if pinned.returncode:
                    raise ValueError("Save the matching Dolt checkpoint with the product change record")
                revision = checkpoint(pinned.stdout.decode("utf-8"))
                if revision != store.native.head():
                    raise ValueError("Save the matching Dolt checkpoint with the product change record")
                check_records(repo, own, *store.native.graph_snapshot(revision), records)
                evidence = set()
                for path in records:
                    record = read_record(repo, own, repo / path)
                    evidence.update(record_files(repo, own, record))
                    if record['version'] >= 3:
                        check_execution_receipts(record, lambda name: run(repo, 'show', f':projects/{own}/{name}').stdout,
                                                 local=store.local, project=own)
                for path in sorted(evidence):
                    blob = run(repo, "show", ":" + path)
                    if blob.returncode or blob.stdout != (repo / path).read_bytes():
                        raise ValueError(f"Save the exact evidence with the product record: {path}")
            if checks:
                from dolt_project import checkpoint
                from product_validation import check_records

                if not store.direct or committed_pointer is None:
                    raise ValueError('Save the matching direct Dolt checkpoint with the product check record')
                for path in checks:
                    if run(repo, 'cat-file', '-e', f'HEAD:{path}').returncode == 0:
                        raise ValueError(f'Product check records are append-only: {path}')

                def staged_file(path):
                    blob = run(repo, 'show', ':' + path)
                    if blob.returncode != 0:
                        raise ValueError(f'Save the exact evidence with the product check record: {path}')
                    return blob.stdout

                revision = checkpoint(committed_pointer.stdout.decode('utf-8'))
                check_records(repo, own, *store.native.graph_snapshot(revision), checks, read=staged_file)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            return reject("данные Dolt не готовы к коммиту", [str(error)])
    elif (repo.parent / "local/index/index.db").exists():
        result = subprocess.run([sys.executable, str(repo / "infrastructure/deploy/tools/db-export.py"), "--check"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            return reject("выгрузка базы отстала; сохраняй через infrastructure/deploy/tools/save.py", [result.stdout, result.stderr])
    return 0

if __name__ == "__main__":
    sys.exit(check(Path(__file__).resolve().parents[3]))
