"""Repeatable labelled retrieval evaluation, with CPU and character measurements.

Tags: архитектура, сущность, токены
Runs on a synthetic corpus only; makes no model calls and never opens project journals.
python retrieval_eval.py [--output local/retrieval-evaluation.json]
Character reduction is not a measured token/cost reduction. Task-quality evaluation belongs to
context_benchmark.py with real provider usage and owner-verified outcomes.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import statistics
import time
import tracemalloc
import search_engine
import semantic_tags


# Deliberately Russian query/source fixtures retain their original runtime values.
ROWS = [
    ('wt-fixture/projects/own/knowledge/storage.md',1,'Storage','\u041f\u0443\u0442\u044c \u043a \u0431\u0430\u0437\u0435. \u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f. Never delete an old backup before verification.'),
    ('wt-fixture/infrastructure/admin/tools/schema.py',26,'symbol validate_dump','validate_dump(path)\nVerify schema version.'),
    ('wt-fixture/infrastructure/admin/tools/context_packet.py',41,'symbol assert_restored','assert_restored(con, dump_dir)\nVerify restored decisions.'),
    ('wt-fixture/infrastructure/admin/tools/export.py',18,'cli --snapshot','Create a verified backup bundle.'),
    ('wt-fixture/infrastructure/admin/tools/external-profiles.json',4,'external profile media-info','Read audio and video metadata with ffprobe.'),
    ('wt-fixture/infrastructure/adapters/codex/skills/entity/SKILL.md',1,'Entity skill','Locate canonical knowledge before creating another file.'),
]
CASES = [
    ('\u043f\u0443\u0442\u0438',0), ('\u0431\u0430\u0437\u0430',0), ('\u0440\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f',0), ('backup',0), ('database',0),
    ('validate_dump',1), ('assert_restored',2), ('assert_restord',2), ('--snapshot',3),
    ('media-info',4), ('ffprobe',4), ('canonical knowledge',5),
]


def semantic_evaluation():
    """Independent expected/forbidden meanings, not an implementation parity oracle."""
    senses = [semantic_tags.Sense(tag, 'Fixture meaning ' + tag, category='audit', aliases=tuple(aliases))
              for tag, aliases in [
                  ('api-v1', []), ('api.v1', []),
                  ('database-backup', [('en', 'database backup')]),
                  ('backup-policy', [('en', 'backup policy')]),
                  ('knowledge-card', [('en', 'knowledge card')]),
                  ('castle', [('en', 'fortress'), ('ru', 'крепость'), ('ru', 'замок')]),
                  ('door-lock', [('en', 'door lock'), ('ru', 'запор'), ('ru', 'замок')]),
                  ('cpp', [('en','C++')]), ('csharp', [('en','C#')]),
                  ('отчёт-v1', []), ('отчет-v1', [])]]
    dictionary = semantic_tags.TagDictionary(senses)
    records = [
        ('Unrelated first record.', ['api-v1'], {'api-v1'}),
        ('Unrelated second record.', ['api.v1'], {'api.v1'}),
        ('A database backup policy.', [], {'database-backup', 'backup-policy'}),
        ('Knowledge.\n\nCard.', [], set()),
        ('A knowledge card.', [], {'knowledge-card'}),
        ('A castle overlooking the valley.', [], {'castle'}),
        ('A door lock holds the door closed.', [], {'door-lock'}),
        ('Uses C++.', [], {'cpp'}), ('Uses C#.', [], {'csharp'}),
        ('Unrelated Unicode record.', ['отчёт-v1'], {'отчёт-v1'}),
        ('Another Unicode record.', ['отчет-v1'], {'отчет-v1'})]
    cases = [('api-v1', {0}), ('api.v1', {1}), ('api v1', set()),
             ('database backup', {2}), ('backup policy', {2}), ('knowledge card', {4}),
             ('castle', {5}), ('крепость', {5}), ('door lock', {6}), ('запор', {6}),
             ('замок', set()), ('unlistedmeaning', set()), ('cpp',{7}), ('C++',{7}),
             ('csharp',{8}), ('C#',{8}), ('отчёт-v1',{9}), ('отчет-v1',{10})]
    with closing(sqlite3.connect(':memory:')) as con:
        con.execute('CREATE TABLE pages(path,line,head,body)')
        con.executemany('INSERT INTO pages VALUES(?,?,?,?)',
                        [(f'unit-{i}.md', 1, 'Neutral', text) for i,(text,_,_) in enumerate(records)])
        search_engine.install(con, [(i+1,'section',0,'',json.dumps(tags)) for i,(_,tags,_) in enumerate(records)], {}, dictionary)
        details, recalls, precisions, reciprocal, abstentions = [], [], [], [], []
        for query, expected in cases:
            hits = search_engine.candidates(con, search_engine.query_terms(query))
            actual = [int(r[0].removeprefix('unit-').removesuffix('.md')) for r in hits]
            top = set(actual[:5])
            if expected:
                recalls.append(len(top & expected)/len(expected))
                precisions.append(len(top & expected)/len(top) if top else 0)
                rank = next((i+1 for i,doc in enumerate(actual) if doc in expected), None)
                reciprocal.append(1/rank if rank else 0)
            else:
                abstentions.append(not actual)
            details.append({'query': query, 'expected': sorted(expected), 'actual': actual,
                            'resolution': dictionary.resolve(query).status})
        errors = []
        for i,(text,tags,expected) in enumerate(records):
            doc = search_engine.document(f'unit-{i}.md',1,'Neutral',text,'section','',json.dumps(tags),search_engine.patterns(dictionary))
            actual = {term.removeprefix('@sense:') for term in doc['norm'] | doc['tags'] if term.startswith('@sense:')}
            if actual != expected:
                errors.append({'unit': i, 'expected': sorted(expected), 'actual': sorted(actual)})
    metrics = {'recallAt5': statistics.mean(recalls), 'precisionAt5': statistics.mean(precisions),
               'mrr': statistics.mean(reciprocal), 'noAnswerAccuracy': statistics.mean(abstentions),
               'conceptAssignmentErrors': len(errors)}
    return {'version':1, 'scope':'paired bilingual meanings and independent positive/negative synthetic labels',
            'cases':len(cases), 'measurements':metrics, 'details':details, 'conceptErrors':errors,
            'qualityGate':all(metrics[k] == 1 for k in ('recallAt5','precisionAt5','noAnswerAccuracy')) and not errors}


def profile_candidates(count=800):
    """Measure local candidate I/O/allocation proxies, never provider token usage."""
    body = 'backup ' + 'qualification '*1400
    measurements = {}
    with closing(sqlite3.connect(':memory:')) as con:
        con.execute('CREATE TABLE pages(path,line,head,body)')
        con.executemany('INSERT INTO pages VALUES(?,?,?,?)', [(f'unit-{i}.md',1,'Neutral',body) for i in range(count)])
        search_engine.install(con, [(i+1,'section',0,'','[]') for i in range(count)], {})
        search_engine.candidates(con, search_engine.query_terms('backup'), hydrate=False)  # Warm local caches equally.
        reference = None
        for name,kwargs in [('full',{}), ('descriptors',{'hydrate':False}), ('cards12',{'body_limit':12})]:
            tracemalloc.start(); start=time.perf_counter(); cpu=time.process_time()
            rows = search_engine.candidates(con, search_engine.query_terms('backup'), **kwargs)
            elapsed, elapsed_cpu = time.perf_counter()-start, time.process_time()-cpu
            _,peak=tracemalloc.get_traced_memory(); tracemalloc.stop()
            positions = [r[:3] for r in rows]
            if reference is None: reference=positions
            measurements[name]={'candidates':len(rows), 'bodyCharactersLoaded':sum(len(r[3]) for r in rows),
                                'elapsedMsWithTracing':round(elapsed*1000,2), 'cpuMsWithTracing':round(elapsed_cpu*1000,2),
                                'peakPythonBytes':peak, 'sameRanking':positions==reference}
            del rows
    return {'scope':'synthetic candidate phase; tracing overhead included; excludes inventory and full CLI latency',
            'measurements':measurements, 'providerCalls':0, 'tokens':'not measured'}


def baseline(con,query):
    """Frozen pre-update search behaviour for this fixed fixture, not a runtime search option."""
    words=[w for w in re.findall(r'\w+',query.lower().replace('\u0451','\u0435')) if len(w)>1 and w not in search_engine.STOP]
    terms=list(dict.fromkeys(w if len(w)<5 else w[:max(4,len(w)-(3 if len(w)>=8 else 2))] for w in words))
    rows=con.execute("SELECT rowid,path,line,head,body FROM pages WHERE pages MATCH ? ORDER BY bm25(pages,0,0,4,1) LIMIT 400",(' OR '.join('"%s"*' % t for t in terms),)).fetchall()
    return [r[0] for r in sorted(rows,key=lambda r:(-sum(t in (r[3]+'\n'+r[4]).lower() for t in terms),r[0]))]


def evaluate():
    with closing(sqlite3.connect(':memory:')) as con:
        try:
            con.execute('CREATE VIRTUAL TABLE pages USING fts5(path UNINDEXED,line UNINDEXED,head,body)')
        except sqlite3.OperationalError:
            return {'complete':False,'error':'FTS5 is required only to compare with the frozen baseline'}
        con.executemany('INSERT INTO pages VALUES(?,?,?,?)',ROWS)
        meta=[]
        for i,(path,line,head,body) in enumerate(ROWS,1):
            kind='symbol' if head.startswith('symbol') else 'cli' if head.startswith('cli') else 'profile' if 'profile' in head else 'skill' if path.endswith('SKILL.md') else 'section'
            meta.append((i,kind,0,head,''))
        search_engine.install(con,meta,{})
        runs,details={},[]
        for mode in ('baseline','multichannel'):
            elapsed,cpu,reciprocal,recall=[],[],[],[]
            for query,index in CASES:
                for _ in range(5):
                    start=time.perf_counter(); c0=time.process_time()
                    if mode=='baseline': ids=baseline(con,query)
                    else:
                        hits=search_engine.candidates(con,search_engine.query_terms(query))
                        ids=[next(i for i,r in enumerate(ROWS,1) if r[:2]==h[:2]) for h in hits]
                    elapsed.append((time.perf_counter()-start)*1000)
                    cpu.append((time.process_time()-c0)*1000)
                rank=ids.index(index+1)+1 if index+1 in ids else None
                reciprocal.append(1/rank if rank else 0)
                recall.append(bool(rank and rank<=5))
                details.append({'mode':mode,'query':query,'expectedPath':ROWS[index][0],'rank':rank})
            runs[mode]={'recallAt5':sum(recall)/len(recall),'mrr':sum(reciprocal)/len(reciprocal),
                        'medianMs':statistics.median(elapsed),'p95Ms':sorted(elapsed)[int(.95*len(elapsed))-1],
                        'meanCpuMs':statistics.mean(cpu),'iterations':len(elapsed)}
    text=('Background without relevant terms. '*150)+'\n\nCurrent policy.\n\nNever delete the old backup before verifying its replacement.\n\nKeep the checksum.\n\n'+('Historical appendix. '*150)
    bounded,spans,partial=search_engine.excerpt(text,'backup')
    packet={'required':{'maps':[{'text':'Mandatory rules remain whole.'}]},'context':[{'body':text}]}
    before=len(json.dumps(packet,ensure_ascii=False,indent=2))
    packet['context'][0]={'body':bounded,'partial':partial,'spans':spans}
    after=len(json.dumps(packet,ensure_ascii=False,separators=(',',':')))
    semantic = semantic_evaluation()
    return {'version':1,'complete':True,'scope':'fixed synthetic corpus; not real-world recall or task quality',
            'cases':len(CASES),'measurements':runs,'details':details,
            'context':{'baselineCharacters':before,'boundedCharacters':after,'requiredMapsPreserved':True,
                       'negationPreserved':'Never delete' in bounded,'tokens':'not measured','providerCalls':0},
            'semanticQuality':semantic,
            'qualityGate':runs['multichannel']['recallAt5']==1 and 'Never delete' in bounded and semantic['qualityGate']}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--profile-candidates',action='store_true',help='Compare full, descriptor-only and 12-card candidate allocations')
    args=parser.parse_args(argv)
    result=evaluate()
    if args.profile_candidates:
        result['candidateProfile']=profile_candidates()
    text=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(text,encoding='utf-8')
    print(text)
    return 0 if result.get('qualityGate') else 3


if __name__=='__main__': raise SystemExit(main())
