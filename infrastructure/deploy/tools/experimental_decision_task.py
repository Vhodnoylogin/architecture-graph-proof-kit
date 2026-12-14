"""Disabled prototype: save a verified direct owner quote before a plan exists.

This module is not dispatched by AGPK hooks. Callers must supply the real session and
session root from a trusted host adapter. It preserves unrelated pending Dolt data by
refusing to save when isolation is required. It does not grant source-edit admission.
"""
from contextlib import closing
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import tempfile

import assignment_source
import cycle_supervisor as supervisor
from dolt_project import ProjectStore, checkpoint
from dolt_session import DoltSession
from package_runtime import verify_projection
import product_bootstrap as bootstrap
from product_authority import configured
from save_lock import SaveLock
from scoped_save import commit


def _store_task_intent(intents, binding):
    """Preserve exact task evidence, including on long local Windows paths."""
    intents = Path(intents)
    if intents.resolve() != intents:
        raise ValueError('The task decision directory must not contain links')
    if os.name == 'nt':
        native = str(intents)
        if not native.startswith('\\\\?\\'):
            native = ('\\\\?\\UNC\\' + native[2:]) if native.startswith('\\\\') else ('\\\\?\\' + native)
        intents = Path(native)
    intents.mkdir(parents=True, exist_ok=True)
    intent = intents / (binding['bindingSha256'] + '.json')
    raw = (json.dumps(binding, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode('utf8')
    if intent.exists():
        if intent.is_symlink() or intent.read_bytes() != raw:
            raise ValueError('The immutable task binding changed')
        return
    with tempfile.NamedTemporaryFile(dir=intents, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, intent)
    finally:
        temporary.unlink(missing_ok=True)


def record(repo, project, *, session, product, checkout, sessions, source, task_id, task_text,
           w2_fixture=False, w2_registered=False):
    """Record exactly one owner quote, scoped to the started task; never authorize edits."""
    if not isinstance(source, dict) or set(source) != {'thread', 'message', 'quote'}:
        raise ValueError('Supply one exact owner source reference and quote')
    repo, checkout = Path(supervisor._path(repo)), Path(supervisor._path(checkout))
    if w2_registered:
        import experimental_w2_standard
        experimental_w2_standard.require_registered(repo, project, product, checkout, session)
    if w2_fixture:
        import experimental_w2_standard
        experimental_w2_standard.require_fixture(repo, checkout)
        fixture_gate = bootstrap._gate_for(repo, project)
        fixture_head = fixture_gate.graph_cli.commit_sha(repo, 'HEAD')
        fixture_policy = fixture_gate.policy_at(repo, project, fixture_head)
        fixture_gate.required_checks(fixture_policy, product)
        if fixture_policy[product].get('workflow', 1) != 2:
            raise ValueError('The coordinator task fixture requires Workflow 2')
    if not supervisor.enabled(repo, project):
        raise ValueError('The journal is not enrolled in the supervisor')
    target = bootstrap._product(repo, project, supervisor.protected_targets(), product, checkout)
    bootstrap._started(session, target)
    gate = import_module('product-gate')
    product_checkout = gate.Checkout(checkout)
    base = product_checkout.head()
    if not product_checkout.clean():
        raise ValueError('Use the exact clean product checkout')
    def bind():
        return assignment_source.bind_task(
            sessions, thread=source['thread'], message=source['message'], quote=source['quote'],
            session=session, project=project, product=product, checkout=str(checkout),
            task_id=task_id, task_text=task_text, product_commit=base)
    binding = bind()
    store = ProjectStore(repo, project)
    if not store.direct:
        raise ValueError('Task decisions require direct Dolt storage')
    cli = import_module('dependency-graph')
    ledger = import_module('ledger')
    decision_store = import_module('decision_store')
    marker = '\nAGPK task binding: ' + binding['bindingSha256']
    reference = 'codex:' + source['thread'] + ':' + source['message'] + marker
    intents = store.local / 'agpk-task-decisions' / project
    with SaveLock(store.local / 'save.lock', report=False):
        verify_projection(repo, project)
        store.require_readable()
        if cli.active_project(repo)[0] != project:
            raise ValueError('Use the active project journal branch')
        head = store.git('rev-parse', '--verify', 'HEAD').stdout.strip()
        authority = configured(repo, project)
        owner = authority.get('commit')
        baseline_kind = 'enrolled-owner-commit'
        if not owner and (w2_fixture or w2_registered):
            if authority.get('mode') == 'signed':
                from product_authority import verify_signed
                verify_signed(repo, project, head)
                baseline_kind = 'verified-signed-baseline'
            elif authority == {'version': 1}:
                baseline_kind = 'current-journal-not-owner-approval'
            else:
                raise ValueError('The fixture owner baseline configuration requires review')
            owner = head
        if not owner or cli.git(repo, 'merge-base', '--is-ancestor', owner, head, check=False).returncode:
            raise ValueError('The enrolled owner baseline is required and must remain in journal history')
        for state in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply'):
            path = Path(store.git('rev-parse', '--path-format=absolute', '--git-path', state).stdout.strip())
            if path.exists():
                raise ValueError('Finish the current Git operation before recording a task decision')
        pointer = f'projects/{project}/index/dolt-head.json'
        if store.git('diff', '--cached', '--name-only', '-z', '--', ':(literal)' + pointer).stdout:
            raise ValueError('The Dolt checkpoint is already staged')
        saved = store.point_at(head)
        native_head, _, parents = store.native.scope_position()
        if native_head != saved and parents != (saved,):
            raise ValueError('Other unsaved Dolt history requires isolated preparation')
        path = repo / pointer
        if (path.resolve() != path or not path.is_file()
                or checkpoint(path.read_text(encoding='utf8')) not in {saved, native_head}):
            raise ValueError('The working Dolt checkpoint differs from the journal')
        _store_task_intent(intents, binding)
        persisted = store.native.snapshot(saved)
        matches = [row for row in persisted['decisions'] if (row.get('ref') or '').endswith(marker)]
        if matches:
            if (len(matches) != 1 or matches[0]['ref'] != reference or matches[0]['scope'] != product
                    or matches[0]['text'] != source['quote'] or matches[0]['goal'] != task_id
                    or matches[0]['status'] != 'accepted'):
                raise ValueError('The saved task decision conflicts with this binding')
            events = [row for row in persisted['decision_events'] if row['decisionId'] == matches[0]['id']]
            if (len(events) != 1 or events[0]['statusTo'] != 'accepted' or events[0]['ref'] != reference
                    or events[0]['actor'] != 'primary-model'):
                raise ValueError('The saved task decision history conflicts with this binding')
            working = store.native.working_snapshot()
            if ([row for row in working['decisions'] if row['id'] == matches[0]['id']] != matches
                    or [row for row in working['decision_events'] if row['decisionId'] == matches[0]['id']] != events):
                raise ValueError('The task decision changed in the working journal')
            result = {'status': 'saved', 'decisionId': matches[0]['id'], 'taskBinding': binding,
                      'journalCommit': head, 'doltCommit': saved, 'reused': True}
            return ({**result, 'baselineCommit': owner, 'baselineKind': baseline_kind}
                    if w2_fixture or w2_registered else {**result, 'ownerCommit': owner})
        changes = store.native._working_changes()
        if native_head != saved and changes:
            raise ValueError('Other working Dolt changes require isolated preparation')
        if not changes and native_head == saved:
            with closing(DoltSession(store, under_save_lock=True)) as connection:
                def insert_scoped(con, table, columns, values, tail=''):
                    return ledger.insert_row(con, table, columns, values, tail, local=store.local)
                decision_id = decision_store.create(connection, insert_scoped, at=ledger.now(),
                    goal=task_id, text=source['quote'], scope=product, ref=reference,
                    status='accepted', actor='primary-model')
                connection.commit()
        else:
            decision_id = None
        _, working, _ = store.native.scope_position()
        revision = native_head if native_head != saved else 'WORKING'
        summary, = store.native._queries([f"SELECT * FROM DOLT_DIFF_SUMMARY('{saved}', '{revision}')"])
        if ({row.get('to_table_name') for row in summary} != {'decisions', 'decision_events'}
                or any(row.get('schema_change') or row.get('diff_type') != 'modified' for row in summary)):
            raise ValueError('Other working Dolt rows require isolated preparation')
        for table in ('decisions', 'decision_events'):
            rows, = store.native._queries([f"SELECT * FROM DOLT_DIFF('{saved}', '{revision}', '{table}') LIMIT 2"])
            if len(rows) != 1 or rows[0].get('diff_type') != 'added':
                raise ValueError('Other working Dolt rows require isolated preparation')
            field = 'to_id' if table == 'decisions' else 'to_decisionId'
            if table == 'decisions' and decision_id is None:
                decision_id = rows[0].get(field)
            if rows[0].get(field) != decision_id or rows[0].get('to_ref') != reference:
                raise ValueError('Pending rows belong to another task')
            if table == 'decisions' and (rows[0].get('to_goal') != task_id or rows[0].get('to_text') != source['quote']
                                          or rows[0].get('to_status') != 'accepted' or rows[0].get('to_scope') != product):
                raise ValueError('Pending task decision differs from its owner source')
            if table == 'decision_events' and (rows[0].get('to_statusTo') != 'accepted'
                                                or rows[0].get('to_actor') != 'primary-model'):
                raise ValueError('Pending task decision history differs')
        if bind() != binding or product_checkout.head() != base or not product_checkout.clean():
            raise ValueError('The owner source or product checkout changed before save')
        bootstrap._started(session, target)
        scope = {'version': 1, 'gitHead': head, 'paths': [], 'dolt': {'base': saved, 'working': working}}
        result = commit(repo, project, store, scope, 'Save verified task decision ' + task_id,
                        store.git, lambda *_args, **_kwargs: None)
        outcome = {'status': 'saved', 'decisionId': decision_id, 'taskBinding': binding,
                   'reused': False, **result}
        return ({**outcome, 'baselineCommit': owner, 'baselineKind': baseline_kind}
                if w2_fixture or w2_registered else {**outcome, 'ownerCommit': owner})
