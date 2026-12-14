"""Non-admitting prototype: combine source, task and owner baseline evidence.

No production gate imports this module. All materialized baseline views and consumer
identities must be supplied by a trusted host adapter, never by the model or its command.
Verifying the semantic scope of an owner's message remains the coordinator's responsibility.
"""
from hashlib import sha256
import json
from pathlib import Path

import assignment_source
import owner_baseline_preserve
from product_authority import configured


def issue(*, repo, project, sessions, source, consumer, owner_commit, baseline_manifest,
          baseline_files, views, plan_bytes, technical_files, decision):
    """Build task-specific evidence without granting edits or asserting semantic approval."""
    sources = source if isinstance(source, list) else [source]
    if (not 1 <= len(sources) <= 16
            or any(not isinstance(item, dict) or set(item) != {'thread', 'message', 'quote'} for item in sources)
            or any(not all(isinstance(item[key], str) for key in ('thread', 'message', 'quote')) for item in sources)
            or len({(item['thread'], item['message']) for item in sources}) != len(sources)
            or not isinstance(consumer, dict)
            or set(consumer) != {'session', 'product', 'checkout', 'productCommit'}
            or not isinstance(plan_bytes, bytes) or not plan_bytes
            or not isinstance(technical_files, dict) or not technical_files
            or any(not isinstance(name, str) or not name or not isinstance(data, bytes)
                   for name, data in technical_files.items())
            or not isinstance(decision, dict) or set(decision) != {'origin', 'text'}
            or decision['origin'] not in {'owner', 'model'}
            or not isinstance(decision['text'], str) or not decision['text'].strip()):
        raise ValueError('Supply exact source, consumer, technical inputs and a classified decision')
    if decision['origin'] == 'owner' and not any(decision['text'] == item['quote'] for item in sources):
        raise ValueError('An owner decision must be the exact verified quote; interpretations are model proposals')
    authority = configured(Path(repo), project)
    if (not isinstance(owner_commit, str) or not assignment_source.COMMIT.fullmatch(owner_commit)
            or authority.get('commit') != owner_commit or authority.get('mode') == 'signed'):
        raise ValueError('Use the exact currently enrolled owner baseline commit')
    bindings = [assignment_source.bind(
        sessions, thread=item['thread'], message=item['message'], quote=item['quote'],
        session=consumer['session'], project=project, product=consumer['product'], checkout=consumer['checkout'],
        plan_sha256=sha256(plan_bytes).hexdigest(), product_commit=consumer['productCommit']) for item in sources]
    preserved = owner_baseline_preserve.verify(repo, project, baseline_manifest, baseline_files, views)
    # Classification is explicitly the coordinator's interpretation. Exact quote
    # verification is evidence, not a machine proof that this text is authorized.
    record = {'version': 1, 'binding': bindings[0], 'supportingBindings': bindings[1:],
              'ownerBaseline': {'commit': owner_commit, 'preservation': preserved},
              'technicalInputs': {name: sha256(data).hexdigest() for name, data in sorted(technical_files.items())},
              'decision': {'origin': decision['origin'], 'textSha256': sha256(decision['text'].encode('utf8')).hexdigest(),
                           'status': 'accepted' if decision['origin'] == 'owner' else 'proposed',
                           'classification': 'coordinator-interpretation'}}
    raw = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')
    return {**record, 'evidenceSha256': sha256(raw).hexdigest()}


def replay(record, **inputs):
    if issue(**inputs) != record:
        raise ValueError('The assignment, owner baseline or exact task inputs changed')
    return record
