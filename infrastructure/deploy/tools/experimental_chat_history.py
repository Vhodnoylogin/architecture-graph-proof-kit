"""Capture a bounded Codex user-message sequence; no semantic authorization is inferred."""
from hashlib import sha256
import json

import codex_rollout
import assignment_source as source
import cycle_supervisor as supervisor


def prompt_generation(repo, project, session):
    """Observe the last UserPromptSubmit recorded by the enrolled client hook."""
    if not source._bounded(session, source.THREAD):
        raise ValueError('Use the trusted Codex session identifier')
    with supervisor.database() as db:
        row = db.execute("SELECT rowid, turn FROM sessions WHERE repo=? AND project=? AND client='codex' "
                         "AND session=? AND event='UserPromptSubmit' ORDER BY rowid DESC LIMIT 1",
                         (supervisor._path(repo), project, supervisor._session(session))).fetchone()
    if row is None:
        raise ValueError('The trusted Codex UserPromptSubmit generation is unavailable')
    return {'rowid': row['rowid'], 'turnSha256': row['turn']}


def find_direct_quote(root, session, quote):
    """Resolve one direct quote in this session; attached text never supplies authority."""
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 4000:
        raise ValueError('Use a bounded exact user-message quote')
    candidates = []
    seen = set()
    for payload in codex_rollout.responses(root, session):
        identifier = payload.get('id')
        if source._bounded(identifier, source.MESSAGE):
            if identifier in seen:
                raise ValueError('The source message identifier is ambiguous')
            seen.add(identifier)
        if payload.get('type') != 'message' or payload.get('role') != 'user':
            continue
        _user_record(payload)
        if not source._bounded(identifier, source.MESSAGE):
            continue
        try:
            source._message_evidence(payload, session, identifier, quote)
        except ValueError:
            continue
        candidates.append(identifier)
    if len(candidates) != 1:
        raise ValueError('The direct user quotation is absent or ambiguous in the current chat')
    return {'thread': session, 'message': candidates[0], 'quote': quote}


def snapshot(root, session, *, prefix_count=None):
    """Hash ordered direct user.text and attachment identities, without interpreting attachments.

    This is a point-in-time observation, not a lock on Codex's session writer. The
    caller must reread before using a result, and cannot claim atomicity with writes.
    """
    if prefix_count is not None and (type(prefix_count) is not int or prefix_count < 1):
        raise ValueError('The requested user-message prefix is unavailable')
    digest = sha256(b'[')
    count = 0
    for payload in codex_rollout.responses(root, session):
        if payload.get('type') != 'message' or payload.get('role') != 'user':
            continue
        record = _user_record(payload)
        if prefix_count is None or count < prefix_count:
            if count:
                digest.update(b',')
            digest.update(json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8'))
        count += 1
    if not count or prefix_count is not None and prefix_count > count:
        raise ValueError('The requested user-message prefix is unavailable')
    digest.update(b']')
    return {'session': session, 'userMessages': prefix_count or count, 'userMessagesSha256': digest.hexdigest()}


def _user_record(payload):
    content, metadata = payload.get('content'), payload.get('internal_chat_message_metadata_passthrough')
    if (not isinstance(content, list) or not isinstance(metadata, dict)
            or not isinstance(metadata.get('content_item_kinds'), list)
            or len(content) != len(metadata['content_item_kinds'])):
        raise ValueError('A user message has ambiguous content provenance')
    # Earlier clients recorded item kinds but omitted item provenance. Bind the
    # entire turn as opaque context; it cannot supply a verified direct quote.
    details = metadata.get('content_item_metadata', [])
    if not isinstance(details, list) or 'content_item_metadata' in metadata and len(details) != len(content):
        raise ValueError('A user message has ambiguous content provenance')
    texts = []
    for item, kind, detail in zip(content, metadata['content_item_kinds'], details):
        if kind != 'user.text':
            continue
        if (not isinstance(item, dict) or item.get('type') != 'input_text'
                or not isinstance(item.get('text'), str) or not isinstance(detail, dict)
                or detail.get('provenance') != {'type': 'user'}):
            raise ValueError('A direct user text has ambiguous provenance')
        texts.append(item['text'])
    # Bind all accompanying content as context without treating its text as
    # a direct instruction or exposing it in the resulting evidence.
    context = json.dumps({'content': content, 'metadata': metadata}, sort_keys=True,
                         ensure_ascii=False, separators=(',', ':')).encode('utf8')
    return {'id': payload.get('id'), 'texts': texts, 'contextSha256': sha256(context).hexdigest()}
