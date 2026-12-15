"""Replay the AGPK campaign with no reads of historical tests at design time."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
sys.path.insert(0,str(ROOT/'infrastructure/deploy/tools'))
from test_create import digest, freeze
from test_campaign import translation

PIN = 'aad8a69b25ffe21b0af19915ad6c60dcdd1566b7'
FAULTS = {
    'impact/domain': ('dependency_graph', "'requires', 'uses-test', 'uses-runtime', 'uses-build', 'uses-operations'}:", "'none', 'uses-test', 'uses-runtime', 'uses-build', 'uses-operations'}:"),
    'impact/typical': ('dependency_graph', "if parent is not None]", "if parent is not None and parent['via']==identifier]"),
    'version/domain': ('dependency_graph', 'return lower <= version','return lower < version'),
    'version/typical': ('dependency_graph', 'or version < upper','or version >= upper'),
    'media/domain': ('workspace_media',"if approval.get(use['sha256'])!='released':",'if False:'),
    'media/typical': ('workspace_media','history[:-keep]', 'history[:]'),
    'scope/observation': ('dependency_graph', "'via': source, 'edge': edge", "'via': target, 'edge': edge"),
    'scope/invalid': ('dependency_graph', "raise ValueError('Empty version range')", 'pass'),
    'scope/revision': ('dependency_graph', 'upper is None or version < upper','upper is not None and version < upper'),
    'scope/integrity': ('dependency_graph', "if relation in {'specifies', 'defines', 'checked-by'", "if relation in {'affects', 'defines', 'checked-by'"),
    'scope/concurrency': ('workspace_media', 'for use in uses:\n        approval', 'for use in uses[:1]:\n        approval'),
}


def machine(key, states, axes, rows, typical):
    rules = [{'from':s,'to':d,'when':event,'observe':label} for s,event,d,label in rows]
    return dict(profile='machine',root=key,states=states,initial=states[0],axes=axes,
                rules=rules,prior=rules[:1],typical=typical,basis='lead-selected nominal example')


def design():
    clauses = dict(impact='Propagate changes to dependent features.',
                   version='Respect version bounds.',media='Keep referenced media.')
    models = {}
    models['impact'] = machine('impact',['dormant','affected'],
        dict(edge=['unrelated','requires','specifies']),[
        ('dormant',dict(edge='unrelated'),'dormant','ignore'),
        ('dormant',dict(edge='requires'),'affected','reach'),
        ('dormant',dict(edge='specifies'),'affected','reach'),
        ('affected',{},'affected','retain')],[dict(edge='requires'),dict(edge='requires')])
    labels = ['2.3.6','2.3.7','2.3.8','2.99.99','3.0.0','3.0.1']
    models['version'] = machine('version',['ready'],dict(version=labels),[
        ('ready',dict(version=v),'ready','allow' if 1<=i<=3 else 'deny')
        for i,v in enumerate(labels)],[dict(version='2.3.8')])
    models['media'] = machine('media',['ready'],dict(old=[False,True],released=[False,True]),[
        ('ready',dict(old=o,released=r),'ready','expired' if r and o else
         'current-or-unknown-release' if r else 'review-or-hold')
        for o in (False,True) for r in (False,True)],[dict(old=False,released=True)])
    checks = dict(observation='Check shortest distances and actual via edges for every reached node',
                  invalid='Empty range raises ValueError',revision='2.3.7+ includes later majors',
                  integrity='Check all requirement seeds and ignore affects and motivates',
                  concurrency='Second unreviewed use vetoes expiry even if first is expired')
    api = """Python unittest. dependency_graph.impact(nodes,edges,start) returns list of dicts
with id, via (predecessor id), edge (original edge dict). Reach fixed point along
requires from target_id to source_id and specifies from source_id to target_id,
never include seed even in cycles. No duplicates. Compare every feature and
requirement as seed against independent shortest paths. Check every feature has
one belongs-to edge to product. No implementation inference from feature state.
dependency_graph.version_matches(version,expression) returns bool on numeric
versions. Use >=2.3.7,<3.0.0. workspace_media.expiration(uses,policy,keep)
returns verdict for all media consumers. keep=3, history oldest first.
Snapshot uses node kind and edge relation. Its product is the top-level product id.
An empty range includes contradictory constraints. Include 2.3.10 and reverse shared consumers.
test_campaign.derive(model) returns cases (state, inputs, next, verdict, rule),
prefixes keyed by state containing shortest list of case indices to it,
typical index list, crossings (low,high,input) of adjacent values changing
next or verdict. ValueError on overlaps, missing rows, unreachable states,
violated prior observation. Compare supplied models including joint inputs."""
    fixture = """Test file under infrastructure/admin/tools/tests, root parents[4],
prepend infrastructure/deploy/tools. Read docs/development/campaign-packet.json
assessment.translation.models and docs/development/graph-snapshot.json with UTF8.
Map snapshot nodes by id, use edges list directly. Each use dict has task,sha256,
category='media',products=['p'],releases={'p':'1'}. Policy has reviewed mapping
task to digest to 'released' or absent and releases={'p':['1','2','3','4']}.
For current use release '2'. Use only in-memory fixtures."""
    return dict(version=3,lead='lead',writer='campaign-author',critic='campaign-critic',
                products={'architecture-toolkit':PIN},api=api,fixture=fixture,
                prompt=' '.join(clauses.values()),axioms=clauses,models=models,
                controls={k:digest(list(v)) for k,v in FAULTS.items()},
                facets={k:dict(check=v) for k,v in checks.items()},
                spans=[dict(quote=(' ' if i else '')+v,models=[k],intent=intent)
                       for i,((k,v),intent) in enumerate(zip(clauses.items(),[
                           'Reverse requires or follow specifies along reachable paths',
                           'Half-open stable release range from 2.3.7 to 3.0.0',
                           'Every media consumer must be released and outside last three releases']))])


def packet():
    plan = design()
    challenges = [
        'Traverse requires backwards. Check shorter direct paths, exclude the seed and unrelated nodes.',
        'Compare numeric 2.3.10, lower equality and exclusive upper, not strings.',
        'Require literal released for each task and hash. A second unapproved use must veto expiry.',
    ]
    plan['assessment'] = dict(critic=plan['critic'],
        translation='d59355f8771f4e6ea31263aad51bc0f252b2a60f7551b95b32f3557c81160851',
        reviews=[dict(index=i,status='aligned',challenge=c) for i,c in enumerate(challenges)])
    return freeze(plan)


if __name__=='__main__':
    if packet() != json.loads((HERE/'campaign-packet.json').read_bytes()):
        raise ValueError('Packet changed')
    print(packet()['sha256'])
