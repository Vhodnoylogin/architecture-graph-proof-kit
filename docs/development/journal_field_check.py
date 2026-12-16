import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
from federated_graph_sources import GitTree
from federated_journal import load
from workspace_monitor import journal_findings

with TemporaryDirectory() as name:
    repo=Path(name).resolve()
    def run(*args):
        return subprocess.check_output(['git','-c','user.name=Fixture','-c','user.email=test@example.invalid',
                                        *args],cwd=repo).decode().strip()
    run('init','-q')
    def save():
        run('add','.')
        run('commit','-qm','fixture')
        return run('rev-parse','HEAD')
    def view(project,revision):
        return dict(project=project,journalCommit=revision,
                    graph=dict(journalGraph=load(GitTree(repo,revision),project,set())))
    for pid in ('atlas','beacon'):
        root=repo/'projects'/pid
        (root/'index').mkdir(parents=True)
        raw=pid.encode()
        (root/'result').write_bytes(raw)
        node=dict(id=pid,title=pid,kind='project',source=dict(path='result',sha256=hashlib.sha256(raw).hexdigest()))
        (root/'index/journal-graph.json').write_text(json.dumps(dict(version=1,project=pid,nodes=[node],edges=[])))
    first=save()
    assert not journal_findings('atlas',view('atlas',first),first)
    assert journal_findings('atlas',view('beacon',first),first)[0][0]=='foreign-graph'
    root=repo/'projects/atlas'
    (root/'result').write_bytes(b'beacon')
    second=save()
    assert journal_findings('atlas',view('atlas',first),second)[0][0]=='stale-graph'
    assert journal_findings('atlas',view('atlas',second),second)[0][0]=='journal-source-stale'
    assert not journal_findings('beacon',view('beacon',second),second)
    (root/'result').unlink()
    last=save()
    assert journal_findings('atlas',view('atlas',last),last)[0][0]=='journal-source-missing'
    assert not journal_findings('atlas',view('atlas',first),first)
    print('PASS two independent journals, foreign generation, stale SHA, swapped bytes, missing source and replay')
