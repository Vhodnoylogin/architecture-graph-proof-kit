"""Additional generator faults. Run from a trusted, clean source checkout."""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'infrastructure/deploy/tools'), str(ROOT/'infrastructure/admin/tools/tests')]
import test_campaign as campaign

controls=[
("if len(hits) != 1:", "if not hits:"),
("len(paths)!=len(states) or len(used)!=len(rules)", "False"),
("if not subset or any(result(c)!=(inv['to'],inv['observe']) for c in subset):", "if False:"),
("if result(cases[low]) != result(row):","if result(cases[low]) == result(row):"),
("paths[state]+[len(cases)]","paths[state]"),
("trace.append(idx)","trace.append(0)"),
("if response['provenance']['status'] != 'completed':","if False:"),
("if digest(observations) != item['evidence']:","if False:"),
("o['reached'] is True and o['cleanRun'] is True","o['cleanRun'] is True"),
("observed['source'] != receipt['source']","False"),
("item['status']!='aligned'","False"),
("record['sha256'] or assessment", "assessment['translation'] or assessment"),
("if cursor != len(plan['prompt']) or covered != plan['models'].keys():","if False:"),
("if not plan['prompt'].startswith(quote,cursor):","if False:"),
("compact(event[k])==compact(v)","event[k]==v"),
]

def measure():
    path = Path(campaign.__file__)
    source = path.read_text(encoding='utf8')
    if subprocess.check_output(['git','show','HEAD:'+path.relative_to(ROOT).as_posix()],cwd=ROOT)!=source.encode():
        raise ValueError('Check the campaign source revision')
    for before,after in [('', ''), *controls]:
        if before and source.count(before)!=1:
            raise ValueError(before)
        exec(compile(source.replace(before,after),str(path),'exec'),vars(campaign))
        suite = unittest.defaultTestLoader.loadTestsFromNames(['test_campaign_blind','test_campaign_protocol'])
        result = unittest.TestResult()
        suite.run(result)
        print(before or 'baseline',result.testsRun,len(result.failures),len(result.errors))
        if (not result.testsRun or result.skipped or result.errors or result.expectedFailures
                or result.unexpectedSuccesses or bool(result.failures)!=bool(before)):
            raise ValueError('Review detection for '+before)


if __name__=='__main__':
    measure()
