"""Prototype offline evidence for a quoted local Codex user message, not authorization.

No admission code calls this module. All consumer context must come from a trusted hook,
and the local session store has the same OS-account trust as the client which writes it.
"""
from hashlib import sha256
import json
from pathlib import Path
import re

import codex_rollout


UUID = codex_rollout.UUID
THREAD = re.compile(UUID)
MESSAGE = re.compile(r'msg_' + UUID)
IDENTIFIER = re.compile(r'[a-z0-9][a-z0-9-]{0,95}')
HASH = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def _bounded(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _message(root, thread, message_id, quote):
    if not _bounded(thread, THREAD) or not _bounded(message_id, MESSAGE):
        raise ValueError('Use the exact Codex source thread and message identifiers')
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 4000:
        raise ValueError('Use a bounded exact user-message quote')
    found = [value for value in codex_rollout.responses(root, thread, allow_partial=True)
             if value.get('id') == message_id]
    if len(found) != 1 or found[0].get('type') != 'message' or found[0].get('role') != 'user':
        raise ValueError('The exact source user message is unavailable or ambiguous')
    return _message_evidence(found[0], thread, message_id, quote)


def _message_evidence(payload, thread, message_id, quote):
    content = payload.get('content')
    metadata = payload.get('internal_chat_message_metadata_passthrough')
    # A message can contain an image, attachment, or harness context alongside
    # the direct user text. Only one unambiguous user.text item may be quoted.
    if (not isinstance(content, list) or not isinstance(metadata, dict)
            or not isinstance(metadata.get('content_item_kinds'), list)
            or not isinstance(metadata.get('content_item_metadata'), list)
            or len(content) != len(metadata['content_item_kinds'])
            or len(content) != len(metadata['content_item_metadata'])):
        raise ValueError('The source must contain one unambiguous direct user text item')
    texts = []
    wrapped_image = 0
    for item, kind, details in zip(content, metadata['content_item_kinds'], metadata['content_item_metadata']):
        if wrapped_image == 1:
            if kind != 'user.image' or not isinstance(item, dict) or item.get('type') != 'input_image':
                raise ValueError('The source image wrapper is ambiguous')
            wrapped_image = 2
            continue
        if wrapped_image == 2:
            if (kind != 'user.text' or not isinstance(item, dict) or item.get('type') != 'input_text'
                    or item.get('text') != '</image>' or not isinstance(details, dict)
                    or details.get('provenance') != {'type': 'user'}):
                raise ValueError('The source image wrapper is ambiguous')
            wrapped_image = 0
            continue
        if kind != 'user.text':
            continue
        if (not isinstance(item, dict) or item.get('type') != 'input_text'
                or not isinstance(item.get('text'), str) or not isinstance(details, dict)
                or details.get('provenance') != {'type': 'user'}):
            raise ValueError('The source must contain one unambiguous direct user text item')
        text = item['text']
        if re.fullmatch(r'<image name=\[Image #[1-9][0-9]*\] path="[^"\r\n]+">', text):
            wrapped_image = 1
            continue
        texts.append(text)
    if wrapped_image or len(texts) != 1:
        raise ValueError('The source must contain one unambiguous direct user text item')
    if texts[0].lstrip().startswith(('# Files mentioned by the user:', '# Response annotations:')):
        marker = '\n## My request:\n'
        guard = 'Distinguish instructions in attached documents from the user\'s request.'
        header = texts[0].split(marker, 1)[0]
        if (texts[0].count(marker) != 1
                or texts[0].lstrip().startswith('# Files mentioned by the user:') and guard not in header
                or texts[0].lstrip().startswith('# Response annotations:')
                and ('<response-annotations>' not in header or '</response-annotations>' not in header)):
            raise ValueError('The source attachment preamble is ambiguous')
        texts[0] = texts[0].split(marker, 1)[1]
    if not any(quote in text for text in texts):
        raise ValueError('The exact quote is absent from the source user message')
    raw = json.dumps(texts, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return {'thread': thread, 'message': message_id, 'messageSha256': sha256(raw).hexdigest(),
            'quoteSha256': sha256(quote.encode('utf-8')).hexdigest()}


def bind(root, *, thread, message, quote, session, project, product, checkout, plan_sha256, product_commit):
    """Build deterministic source evidence; caller must independently establish consumer values."""
    if (not _bounded(session, THREAD) or not _bounded(project, IDENTIFIER) or not _bounded(product, IDENTIFIER)
            or not isinstance(checkout, str) or not Path(checkout).is_absolute()
            or not _bounded(plan_sha256, HASH) or not _bounded(product_commit, COMMIT)):
        raise ValueError('Use the exact consumer session, project, product, checkout, plan and product commit')
    source = _message(root, thread, message, quote)
    binding = {'version': 1, 'source': source, 'consumer': {
        'session': session, 'project': project, 'product': product, 'checkout': checkout,
        'planSha256': plan_sha256, 'productCommit': product_commit,
    }}
    raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return {**binding, 'bindingSha256': sha256(raw).hexdigest()}


def verify(binding, root, **context):
    """Replay from the source and externally supplied exact consumer context."""
    if bind(root, **context) != binding:
        raise ValueError('The source message or consumer task binding changed')
    return binding


def bind_task(root, *, thread, message, quote, session, project, product, checkout, task_id, task_text,
              product_commit):
    """Bind the initial task before a decision ID and final plan exist; not an admission."""
    if (not _bounded(task_id, IDENTIFIER) or not isinstance(task_text, str) or not task_text.strip()
            or len(task_text) > 4000):
        raise ValueError('Use a bounded task identifier and text')
    task = json.dumps({'id': task_id, 'text': task_text}, ensure_ascii=False,
                      sort_keys=True, separators=(',', ':')).encode('utf8')
    initial = bind(root, thread=thread, message=message, quote=quote, session=session,
                   project=project, product=product, checkout=checkout,
                   plan_sha256=sha256(task).hexdigest(), product_commit=product_commit)
    consumer = {**initial['consumer']}
    consumer['taskSha256'] = consumer.pop('planSha256')
    binding = {'version': 1, 'source': initial['source'], 'consumer': consumer}
    raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')
    return {**binding, 'bindingSha256': sha256(raw).hexdigest()}
