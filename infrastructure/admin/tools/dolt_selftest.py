"""Exercise the default Dolt deployment against a local Git remote with two PCs."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
from temporary_directory import TemporaryDirectory

from selftest import Box, CL, P, PC, PY, cloud_link, expect, future_main, git, legacy_deployment, run
from dolt_runtime import _release as runtime_release, binary

TOOLS = Path('infrastructure/deploy/tools')
PID = 'dolt-demo'
BRANCH = f'projects/{PID}'
CHECKPOINT = f'{BRANCH}/index/dolt-head.json'
FIRST_ID = 260927193152000008


def seed_tool(executable, local):
    _, _, dest = runtime_release(local)
    dest.parent.mkdir(parents=True)
    shutil.copy2(executable, dest)


def deploy(box, executable, pc, store, *flags, pid=PID, env=PC, legacy=None):
    pc.mkdir()
    seed_tool(executable, pc / 'local')
    git(box.root, 'clone', '-q', str(box.bare), str(store))
    args = ('--id', pid, *flags)
    command = (legacy_deployment(store, *args, backend=legacy) if legacy
               else [PY, store / TOOLS / 'init-project.py', *args])
    checked(command, pc, env)
    return pc / box.wt.name


def checked(args, cwd, env=PC):
    code, output = run(args, cwd, env)
    expect(code == 0, f'{args[-1]}: {output[-1200:]}')
    return output


def checkpoint(box):
    return json.loads(git(box.bare, 'show', f'{BRANCH}:{CHECKPOINT}'))['commit']


def write(pc, sql, parameters):
    db = pc / 'local/index/index.db'
    with closing(sqlite3.connect(db)) as con, con:
        con.execute(sql, parameters)


def rows(pc):
    with closing(sqlite3.connect(pc / 'local/index/index.db')) as db:
        expect(db.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'SQLite projection integrity check')
        return db.execute('SELECT id,subject,note FROM journal ORDER BY id').fetchall()


def write_row(pc, number, subject):
    write(pc, 'INSERT INTO journal(id,subject,note) VALUES (?,?,?)', (number, subject, None))


def save(tree, *args):
    return run([PY, tree / TOOLS / 'save.py', *args], tree)


def guard_sqlite(box):
    guard = box.root / 'no-sqlite'
    guard.mkdir(exist_ok=True)
    (guard / 'sitecustomize.py').write_text(
        "import sqlite3\n"
        "def reject(*args, **kwargs):\n"
        "    raise RuntimeError('Direct deployment attempted to open SQLite')\n"
        "sqlite3.connect = sqlite3.dbapi2.connect = reject\n", encoding='utf-8')
    env = dict(PC, PYTHONPATH=str(guard))
    checked([PY, '-c', 'import sqlite3; assert sqlite3.connect.__name__ == "reject"'], box.root, env)
    return env


def test_default_and_readonly_attachment(box, executable):
    pid = 'native-default'
    branch = f'projects/{pid}'
    first_pc, first_store = box.root / 'native-first', box.root / 'native-store-first'
    env = guard_sqlite(box)
    first = deploy(box, executable, first_pc, first_store,
                   '--adapter', 'codex', '--formal-tools', 'off', pid=pid, env=env)
    descriptor = json.loads(git(box.bare, 'show', f'{branch}:{branch}/index/db-storage.json'))
    expect(descriptor == {'version': 1, 'backend': 'dolt', 'workingStore': 'dolt'},
           'The default new project is not direct Dolt')

    ledger = Path('infrastructure/admin/tools/ledger.py')
    checked([PY, first / ledger, 'journal-add', 'experiment', 'TEST', 'Published native row'], first, env)
    knowledge = Path(branch) / 'knowledge' / 'restored.md'
    (first / knowledge).write_text('# Published knowledge\n', encoding='utf-8')
    checked([PY, first / TOOLS / 'save.py', '--push', 'Publish the restore fixture'], first, env)
    tip = git(box.bare, 'rev-parse', branch)
    pin = json.loads(git(box.bare, 'show', f'{branch}:{branch}/index/dolt-head.json'))['commit']

    # Make publication tempting: main now contains changes absent in projects/<id>.
    source = box.root / 'src'
    only_main = Path('infrastructure/deploy/knowledge/after-project-publication.md')
    (source / only_main).write_text('# Newer common kit\n', encoding='utf-8')
    git(source, 'add', '--', only_main.as_posix())
    git(source, 'commit', '-qm', 'Advance main independently of the project')
    git(source, 'push', '-q', str(box.bare), 'main')

    hook = box.bare / 'hooks/pre-receive'
    hook.write_text('#!/bin/sh\necho attempted >> attachment-write.log\nexit 1\n',
                    encoding='utf-8', newline='\n')
    hook.chmod(0o755)
    fmt = ('for-each-ref', '--format=%(refname):%(objectname)')
    before = git(box.bare, *fmt)
    second_pc = box.root / 'native-second'
    second_store = box.root / 'native-store-second'
    try:
        second = deploy(box, executable, second_pc, second_store, pid=pid, env=env)
        expect(git(second, 'rev-parse', 'HEAD') == tip and not git(second, 'status', '--porcelain'),
               'Attachment changed the published project checkout')
        expect(not (second / only_main).exists(), 'Attachment installed files from newer main')
        expect((second / knowledge).read_bytes() == (first / knowledge).read_bytes(),
               'Attachment lost the published knowledge file')
        repo = second_pc / 'local/dolt/projects' / pid / 'repository'
        actual = checked([executable, 'sql', '-r', 'csv', '-q', 'SELECT HASHOF(\'HEAD\') AS revision'], repo, env)
        expect(pin in actual.splitlines(), 'Attachment did not restore the exact Dolt checkpoint')
        expect('Published native row' in checked([PY, second / ledger, 'journal'], second, env),
               'Restored native knowledge row is missing')
        expect((second_pc / 'AGENTS.md').is_file(), 'The local Codex adapter was not restored')

        # Redeployment preserves local work and cannot retry a pending promotion.
        (second_pc / 'local/promote-pending').write_text('Do not publish on attachment\n', encoding='utf-8')
        checked([PY, second / ledger, 'journal-add', 'experiment', 'TEST', 'Unpublished local row'], second, env)
        checked([PY, second_store / TOOLS / 'init-project.py', '--id', pid], second_pc, env)
        expect('Unpublished local row' in checked([PY, second / ledger, 'journal'], second, env),
               'Reattachment lost local author data')
        expect(git(second, 'rev-parse', 'HEAD') == tip and git(box.bare, *fmt) == before,
               'Reattachment moved a local or remote publication ref')
        expect((second_pc / 'local/promote-pending').is_file(), 'Reattachment consumed pending publication')
        expect(not (box.bare / 'attachment-write.log').exists(), 'Attachment attempted a remote write')
    finally:
        hook.unlink()
    for pc in (first_pc, second_pc):
        expect(not list((pc / 'local/index').glob('*.db*')), 'Direct deployment created a legacy database')
    print('Dolt: default native creation, exact read-only attachment and safe reattachment passed')


def test_migration(box, executable):
    pid = 'sqlite-migration'
    pc = box.root / 'migrate-pc'
    checkout = deploy(box, executable, pc, box.root / 'migrate-store', pid=pid, legacy='sqlite')
    write_row(pc, FIRST_ID + 9, 'Existing SQLite row')
    code, out = save(checkout, '--push', 'Store the SQLite fixture')
    expect(code == 0, 'Could not seed SQLite migration: ' + out[-900:])
    old = box.root / 'before-migration'
    old_clone = deploy(box, executable, old, box.root / 'old-store', pid=pid)
    checked([PY, checkout / TOOLS / 'dolt-migrate.py', '--project-id', pid, '--activate'], checkout)
    code, out = save(checkout, '--push', 'Activate the verified Dolt import')
    expect(code == 0, 'Could not deliver the migrated project: ' + out[-900:])
    restored = box.root / 'migrated-pc'
    deploy(box, executable, restored, box.root / 'migrated-store', pid=pid)
    expect(rows(restored) == [(FIRST_ID + 9, 'Existing SQLite row', None)], 'Migrated data did not restore')
    write_row(old, FIRST_ID + 10, 'Still present on the older PC')
    code, out = save(old_clone, '--push', 'Older writer')
    expect(code != 0 and 'сменила хранилище' in out, 'Former SQLite worktree could push across activation: ' + out[-900:])
    expect(len(rows(old)) == 2, 'The older SQLite edits were lost during the refusal')
    print('Dolt: one-project migration, second-machine restore and old writer refusal passed')


def test_cloud_creation(box, executable):
    root = box.root / 'cloud-dolt'
    clone = root / 'ai-project-meta'
    root.mkdir()
    seed_tool(executable, root / 'local')
    git(root, 'clone', '-q', str(box.bare), str(clone))
    cloud_link(root, clone)
    pid = 'cloud-native'
    env = dict(guard_sqlite(box), CLAUDE_CODE_REMOTE='true')
    code, out = run([PY, clone / TOOLS / 'init-project.py', '--cloud', '--new', pid], clone, env)
    expect(code == 0, 'New cloud project could not use Dolt: ' + out[-1200:])
    pointer = git(box.bare, 'show', f'projects/{pid}:projects/{pid}/index/dolt-head.json')
    expect(len(json.loads(pointer)['commit']) == 32, 'Cloud deployment did not publish a Dolt checkpoint')
    descriptor = git(box.bare, 'show', f'projects/{pid}:projects/{pid}/index/db-storage.json')
    expect(json.loads(descriptor)['workingStore'] == 'dolt' and not list((root / 'local/index').glob('*.db*')),
           'Cloud deployment created a projected working store')
    print('Dolt: direct cloud bootstrap with a standard local Git remote passed')


def test_direct_cutover(box, executable):
    pid = 'direct-demo'
    pc = box.root / 'direct-pc'
    mode = ('--adapter', 'codex', '--formal-tools', 'off')
    tree = deploy(box, executable, pc, box.root / 'direct-store', *mode, pid=pid, legacy='projected')
    migration = [PY, tree / TOOLS / 'dolt-migrate.py', '--project-id', pid, '--activate-direct']
    write_row(pc, FIRST_ID + 20, 'Original direct-migration fixture')
    code, out = run(migration, tree)
    expect(code != 0 and 'different author rows' in out, 'Cutover failed to protect dirty SQLite: ' + out[-800:])
    checked([PY, tree / TOOLS / 'save.py', '--push', 'Checkpoint prior author rows'], tree)
    checked(migration, tree)

    env = guard_sqlite(box)

    def command(target, *args):
        return checked([PY, target / TOOLS / 'save.py', *args], target, env)

    def ledger(target, *args):
        return checked([PY, target / 'infrastructure/admin/tools/ledger.py', *args], target, env)

    command(tree, '--push', 'Enable the direct working store')
    expected = 'Original direct-migration fixture'
    expect(expected in ledger(tree, 'journal'), 'Retired projection row is missing in the direct store')
    ledger(tree, 'journal-add', 'experiment', 'TEST', 'Direct local row', 'Unicode Ё')
    expect('Unicode Ё' in ledger(tree, 'journal'), 'An independently reopened process lost a working edit')
    ledger(tree, 'decide', '-', 'Plumbiferous decision fixture', 'integration fixture')
    expect('accepted decision' in ledger(tree, 'search', 'plumbiferous'), 'Direct search lost an auditable decision')
    fresh_pc = box.root / 'native-pc-two'
    fresh = deploy(box, executable, fresh_pc, box.root / 'native-store-two', *mode, pid=pid, env=env)
    other = ledger(fresh, 'journal')
    expect(expected in other and 'Direct local row' not in other, 'Restore ignored the published Dolt pin')

    ledger(fresh, 'journal-add', 'experiment', 'TEST', 'Remote row on second PC')
    command(fresh, '--push', 'Checkpoint second machine')
    code, out = run([PY, tree / TOOLS / 'save.py', '--pull'], tree, env)
    expect(code != 0 and 'author edits' in out, 'Dirty direct set was not protected: ' + out[-800:])
    command(tree, '--push', 'Checkpoint first machine and receive second')
    command(fresh, '--pull')
    other = ledger(fresh, 'journal')
    expect(all(text in other for text in (expected, 'Unicode Ё', 'Remote row on second PC')),
           'Native concurrent changes did not merge')
    expect('Plumbiferous decision fixture' in ledger(fresh, 'decisions'), 'Direct decision did not round-trip')
    result = checked([PY, fresh / TOOLS / 'formal-verify.py'], fresh, env)
    expect(json.loads(result)['status'] == 'disabled', 'Formal mode off unexpectedly runs verification')
    checked([PY, fresh / 'infrastructure/admin/tools/catalog.py', '--check', '--deep'], fresh, env)
    checked([PY, fresh / 'infrastructure/admin/tools/context.py', 'pack', 'storage'], fresh, env)
    for root in (pc, fresh_pc):
        expect(not list((root / 'local/index').glob('*.db*')), 'SQLite data exists in a direct deployment')
    print('Dolt: direct retirement, guard against SQLite, two-PC restore and dirty merge passed')


def test(executable):
    with TemporaryDirectory(prefix='dolt tests-') as temporary:
        box = Box(Path(temporary))
        future_main(box)
        first = deploy(box, executable, box.pc, box.store, '--adapter', 'codex', '--formal-tools', 'off',
                       legacy='projected')
        initial = checkpoint(box)
        write_row(box.pc, FIRST_ID, 'Unicode Ё and exact integer')
        expect(save(first, '--local-only', 'Offline author row')[0] == 0, 'Could not checkpoint locally')
        expect(checkpoint(box) == initial, 'Offline save changed the remote checkpoint')
        write_row(box.pc, FIRST_ID + 2, 'Still unsaved on first PC')

        git(first, 'config', 'remote.origin.pushurl', str(box.root / 'missing.git'))
        expect(save(first, '--push')[0] != 0, 'Failed Git push was reported as delivered')
        expect(checkpoint(box) == initial, 'Unpublished native data changed the project pointer')
        second_pc = box.root / 'pc2'
        second = deploy(box, executable, second_pc, box.root / 'store2')
        expect(rows(second_pc) == [], 'The next PC restored unpublished Dolt rows')
        git(first, 'config', '--unset', 'remote.origin.pushurl')
        code, out = save(first, '--push')
        expect(code == 0 and checkpoint(box) != initial, 'Retry did not publish original checkpoint: ' + out[-900:])

        write_row(second_pc, FIRST_ID + 1, 'Work on second PC')
        code, out = save(second, '--push', 'Disjoint row on PC2')
        expect(code == 0, 'Disjoint Dolt histories did not merge: ' + out[-900:])
        code, out = save(first, '--pull')
        expected = [(FIRST_ID, 'Unicode Ё and exact integer', None), (FIRST_ID + 1, 'Work on second PC', None)]
        expect(code == 0 and rows(second_pc) == expected, 'Committed rows did not round-trip: ' + out[-900:])
        expect(rows(box.pc) == expected + [(FIRST_ID + 2, 'Still unsaved on first PC', None)],
               'A pull lost an unstaged SQLite change or published it without a message')
        config_a = json.loads((box.pc / 'local/paths.json').read_text(encoding='utf-8'))
        config_b = json.loads((second_pc / 'local/paths.json').read_text(encoding='utf-8'))
        expect(config_a['formalVerification'] == 'off' and 'formalVerification' not in config_b,
               'Proof mode was copied between PCs')
        expect(not git(box.bare, 'ls-tree', '-r', '--name-only', BRANCH, '--', f'{BRANCH}/index/db-text'),
               'The Dolt-backed project published a second writable JSONL history')

        write(box.pc, 'UPDATE journal SET note=? WHERE id=?', ('first', FIRST_ID))
        write(second_pc, 'UPDATE journal SET note=? WHERE id=?', ('second', FIRST_ID))
        code, out = save(first, '--push', 'Write the same cell first')
        expect(code == 0, 'First cell update did not publish: ' + out[-900:])
        published = checkpoint(box)
        code, out = save(second, '--push', 'Write the same cell second')
        expect(code != 0 and 'conflict' in out.lower(), 'Native cell conflict was not visible: ' + out[-900:])
        expect(checkpoint(box) == published and rows(second_pc)[0][-1] == 'second',
               'A conflict overwrote the remote pointer or the live local row')
        print('Dolt: projected compatibility, pinned recovery, interrupted publication, merge and conflict passed')
        test_migration(box, executable)
        test_cloud_creation(box, executable)
        test_direct_cutover(box, executable)
        test_default_and_readonly_attachment(box, executable)


if __name__ == '__main__':
    executable = binary(P.local)
    if executable is None:
        raise SystemExit('Run dolt-install.py for the checkout before its integration test')
    test(executable)
