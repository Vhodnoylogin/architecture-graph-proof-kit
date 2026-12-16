"""Prototype: save a single decision locally under the project save lock."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import ledger
from paths import P
from decision_store import create
from dolt_project import ProjectStore, checkpoint
from dolt_session import DoltSession
from package_runtime import verify_projection
from save_lock import SaveLock
from scoped_save import commit
import save


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--request', required=True, type=Path)
    parser.add_argument('--project', required=True)
    parser.add_argument('--product', required=True)
    parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    root = P.repo.parent / 'local' / 'agpk-requests' / args.project
    request = args.request
    if (args.project != P.project_id or request.resolve() != request.absolute()
            or not request.is_relative_to(root) or request.suffix != '.json'
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}', request.stem)):
        raise ValueError('Use a local decision request in the active project')
    key = sha256((args.project + ':' + args.product + ':' + request.stem).encode('utf8')).hexdigest()
    intents = P.repo.parent / 'local' / 'agpk-decision-operations' / args.project
    intent = intents / (key + '.json')
    source = intent if args.recover else request
    if source.resolve() != source.absolute() or not source.is_file() or source.stat().st_size > 16384:
        raise ValueError('Decision operation request is unavailable')
    raw = source.read_bytes()
    data = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(data, dict) or data.keys() != {'version', 'id', 'product', 'goal', 'text', 'source', 'status'}
            or data['version'] != 1 or data['status'] not in {'proposed', 'accepted'}
            or data['product'] != args.product
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}', args.product)
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}', data['id'])
            or request.name != data['id'] + '.json'
            or any(not isinstance(data[key], str) or not data[key].strip() or len(data[key]) > 4000
                   for key in ('goal', 'text', 'source'))):
        raise ValueError('Invalid decision operation request')
    if data['status'] == 'accepted':
        raise ValueError('Accepted decision recording is unavailable until the owner source and task scope '
                         'can be verified; retain this request as a proposal')
    marker = '\nAGPK decision operation: ' + key
    ref = data['source'] + marker
    store = ProjectStore(P.repo, args.project)
    if not store.direct:
        raise ValueError('Decision operations require direct Dolt storage')
    from task_journal import proposal
    if not intent.exists():
        from durable_file import durable_bytes
        intents.mkdir(parents=True,exist_ok=True)
        durable_bytes(intent,raw)
    if intent.is_symlink() or intent.read_bytes()!=raw:
        raise ValueError('Operation body changed')
    result = proposal(P.repo,args.project,data['goal'],data['text'],data['source'],args.product,key)
    if result:
        print(json.dumps(result))
        return
    with SaveLock(store.local / 'save.lock', report=False):
        if source.read_bytes() != raw:
            raise ValueError('Decision operation request changed')
        verify_projection(P.repo, args.project)
        store.require_readable()
        head = store.git('rev-parse', '--verify', 'HEAD').stdout.strip()
        if store.git('branch', '--show-current').stdout.strip() != 'projects/' + args.project:
            raise ValueError('Use the active project journal branch')
        for state in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply'):
            marker_path = Path(store.git('rev-parse', '--path-format=absolute', '--git-path', state).stdout.strip())
            if marker_path.exists():
                raise ValueError('Finish the current Git operation before recording a decision')
        pointer = 'projects/' + args.project + '/index/dolt-head.json'
        if store.git('diff', '--cached', '--name-only', '-z', '--', ':(literal)' + pointer).stdout:
            raise ValueError('Review the staged Dolt checkpoint before recording a decision')
        saved = store.point_at(head)
        native_head, _, parents = store.native.scope_position()
        if native_head != saved and parents != (saved,):
            raise ValueError('Existing unsaved Dolt history requires isolation before this operation')
        pointer_path = P.repo / pointer
        if (pointer_path.resolve() != pointer_path or not pointer_path.is_file()
                or checkpoint(pointer_path.read_text(encoding='utf8')) not in {saved, native_head}):
            raise ValueError('The working Dolt checkpoint differs from the journal')
        if intents.resolve() != intents:
            raise ValueError('The decision operation directory must not contain links')
        intents.mkdir(parents=True, exist_ok=True)
        if intent.exists():
            if intent.is_symlink() or intent.read_bytes() != raw:
                raise ValueError('The immutable decision operation differs from this request')
        else:
            with tempfile.NamedTemporaryFile(dir=intents, delete=False) as temporary:
                temporary.write(raw)
                temporary.flush()
                os.fsync(temporary.fileno())
                pending = Path(temporary.name)
            try:
                os.replace(pending, intent)
            finally:
                pending.unlink(missing_ok=True)
        persisted = store.native.snapshot(saved)
        matches = [row for row in persisted['decisions'] if (row.get('ref') or '').endswith(marker)]
        if matches:
            if (len(matches) != 1 or matches[0]['ref'] != ref or matches[0]['scope'] != args.product
                    or any(matches[0][field] != data[field] for field in ('goal', 'text', 'status'))):
                raise ValueError('Decision operation identity conflicts with the saved journal')
            events = [row for row in persisted['decision_events'] if row['decisionId'] == matches[0]['id']]
            if (len(events) != 1 or events[0]['statusTo'] != data['status'] or events[0]['ref'] != ref
                    or events[0]['actor'] != 'primary-model'):
                raise ValueError('Decision operation history conflicts with the saved journal')
            print(json.dumps({'status': 'saved', 'decisionId': matches[0]['id'], 'journalCommit': head,
                              'doltCommit': saved, 'reused': True}))
            return
        changes = store.native._working_changes()
        if native_head != saved and changes:
            raise ValueError('A staged decision checkpoint has other working changes; preserve and review them')
        if not changes and native_head == saved:
            with closing(DoltSession(store, under_save_lock=True)) as con:
                decision_id = create(con, ledger.insert_row, at=ledger.now(), goal=data['goal'], text=data['text'],
                                     scope=args.product, ref=ref, status=data['status'], actor='primary-model')
                con.commit()
        else:
            decision_id = None
        _, working, _ = store.native.scope_position()
        target_revision = native_head if native_head != saved else 'WORKING'
        summary, = store.native._queries([f"SELECT * FROM DOLT_DIFF_SUMMARY('{saved}', '{target_revision}')"])
        if ({row.get('to_table_name') for row in summary} != {'decisions', 'decision_events'}
                or any(row.get('schema_change') or row.get('diff_type') != 'modified' for row in summary)):
            raise ValueError('Pending journal changes require isolated operation preparation')
        for table in ('decisions', 'decision_events'):
            rows, = store.native._queries([f"SELECT * FROM DOLT_DIFF('{saved}', '{target_revision}', '{table}') LIMIT 2"])
            if len(rows) != 1 or rows[0].get('diff_type') != 'added':
                raise ValueError('Pending journal changes require isolated operation preparation')
            field = 'to_id' if table == 'decisions' else 'to_decisionId'
            if table == 'decisions' and decision_id is None:
                decision_id = rows[0].get(field)
            if rows[0].get(field) != decision_id or rows[0].get('to_ref') != ref:
                raise ValueError('Pending journal changes belong to another operation')
            if table == 'decisions' and any(rows[0].get('to_' + field) != data[field]
                                            for field in ('goal', 'text', 'status')):
                raise ValueError('Decision operation content differs')
            if table == 'decisions' and rows[0].get('to_scope') != args.product:
                raise ValueError('Decision operation product scope differs')
            if table == 'decision_events' and (rows[0].get('to_statusTo') != data['status']
                                                or rows[0].get('to_actor') != 'primary-model'):
                raise ValueError('Decision operation history differs')
        scope = {'version': 1, 'gitHead': head, 'paths': [], 'dolt': {'base': saved, 'working': working}}
        if source.read_bytes() != raw:
            raise ValueError('Decision operation request changed before save')
        result = commit(P.repo, args.project, store, scope, 'Save decision operation ' + data['id'],
                        save.git, save.check_product_changes)
        print(json.dumps({'status': 'saved', 'decisionId': decision_id, 'reused': False, **result}))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
