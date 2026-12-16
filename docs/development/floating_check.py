"""Run isolated saved-procedure and approval replay checks with real Git."""
import sys
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'infrastructure/deploy/tools'))
from project_architecture import resolve, brief
from workspace_layout import git
from tempfile import TemporaryDirectory
from unittest.mock import patch
import chat_activity as activity
pid = 'demo'

def put(path, text):
    path.write_text(text, encoding='utf8')

def dump(path, doc):
    put(path, json.dumps(doc))
from copy import deepcopy
with TemporaryDirectory() as temp:
    repo = Path(temp).resolve()
    git(repo, 'init', '-q')
    git(repo, 'config', 'user.name', 'Fixture')
    git(repo, 'config', 'user.email', 'fixture@example.invalid')

    def commit():
        git(repo, 'add', '.')
        git(repo, 'commit', '-qm', 'test')
        return git(repo, 'rev-parse', 'HEAD')
    target = repo / 'projects' / pid / 'architecture/profile.json'
    target.parent.mkdir(parents=True)
    doc = dict(api=1, project=pid, procedures={})
    for name, after in [('scope', []), ('review', ['scope']), ('qualify', ['review']), ('publish', ['qualify']), ('client-trial', [])]:
        doc['procedures'][name] = dict(state='proposed', after=after, action='seven local stages', check='check pins')
    dump(target, doc)
    assert not brief(repo, pid, commit())
    for n, row in doc['procedures'].items():
        if n != 'client-trial':
            row['state'] = 'adopted'
    dump(target, doc)
    snap = commit()
    assert resolve(repo, pid, snap)['active'] == ['scope', 'review', 'qualify', 'publish']
    assert not brief(repo, 'other', snap)
    with patch.object(activity, 'graph_context', return_value=dict(journalCommit=snap, product='demo')), patch.object(activity, 'observe'):
        text = activity.prompt_context(repo, pid, {}, 'demo', event='pre-tool')
        assert 'seven local' in text and 'client-trial' not in text, text
    for mode in ['cycle', 'foreign', 'inactive', 'missing', 'override', 'duplicate']:
        bad = deepcopy(doc)
        if mode == 'cycle':
            bad['procedures']['scope']['after'] = ['publish']
        if mode == 'foreign':
            bad['project'] = 'other'
        if mode == 'inactive':
            bad['procedures']['scope']['state'] = 'retired'
        if mode == 'missing':
            bad['procedures']['scope']['after'] = ['oops']
        if mode == 'override':
            bad['workflow'] = 1
        dump(target, bad)
        if mode == 'duplicate':
            put(target, '{"api":2,' + target.read_text()[1:])
        try:
            resolve(repo, pid, commit())
        except ValueError:
            pass
        else:
            raise AssertionError(mode)
    assert 'seven local' in brief(repo, pid, snap)
    print('Isolated procedures, prompt, 6 negatives and pinned replay OK')
    from product_baselines import check_registration
    area = repo / 'projects' / pid / 'knowledge/owner-approvals'
    area.mkdir(parents=True)
    body = dict(commit=snap, products={'a': dict(previous=None), 'b': dict(previous=None)})
    raw = b'{"id":1}'
    for peer in ['a', 'b']:
        (area / (peer + '.json')).write_bytes(raw)
    first = commit()
    check_registration(repo, pid, first, 'a', body, raw)
    (area / 'a.json').write_bytes(b'{"id":2}')
    second = commit()
    check_registration(repo, pid, second, 'b', body, raw)
    (area / 'a.json').write_bytes(raw)
    try:
        check_registration(repo, pid, commit(), 'a', body, raw)
    except ValueError:
        print('Replay rejected')
    else:
        raise AssertionError('Replay')
