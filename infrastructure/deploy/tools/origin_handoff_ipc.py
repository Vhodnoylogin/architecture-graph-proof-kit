"""Fixed read-only W4 origin-evidence verifier over line-delimited IPC.

This process does not authorize installation and does not interpret task text.
Its input is supplied by a trusted hook parent, never by a model-facing shell.
"""
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle_supervisor as supervisor
import origin_handoff_w4 as w4


def serve(instream, outstream):
    try:
        first = instream.readline(65537)
        if len(first) > 65536:
            raise ValueError('Verifier context is too large')
        init = json.loads(first)
        if (not isinstance(init, dict) or set(init) != {'repo', 'project', 'targetId', 'session', 'descriptor',
                                                    'planSha256', 'receiptSha256', 'descriptorSha256'}
                or not all(isinstance(v, str) and v for v in init.values())
                or any(not re.fullmatch(r'[0-9a-f]{64}', init[key])
                       for key in ('planSha256','receiptSha256','descriptorSha256'))):
            raise ValueError('Invalid trusted verifier context')
        targets = [item for item in supervisor.protected_targets() if item['id'] == init['targetId']
                   and item['repo'] == supervisor._path(init['repo']) and item['project'] == init['project']]
        if len(targets) != 1:
            raise ValueError('Trusted target is unavailable')
        baseline = {key:init[key] for key in ('planSha256','receiptSha256','descriptorSha256')}
        for line in instream:
            try:
                if len(line) > 65536:
                    raise ValueError('Verifier request is too large')
                request = json.loads(line)
                if request != {'op':'verify'}:
                    raise ValueError('Only fixed evidence verification is available')
                value = w4.verify_standard_w4(Path(init['repo']),init['project'],targets[0],
                                              init['session'],init['descriptor'])
                current = {key:value[key] for key in ('planSha256','receiptSha256','descriptorSha256')}
                if current != baseline:
                    raise ValueError('W4 origin evidence changed after preflight')
                response={'status':'evidence-current','taskScope':'unverified',**current}
            except (ValueError, OSError, KeyError, TypeError) as error:
                response={'status':'unknown','reason':str(error)[:300]}
            outstream.write(json.dumps(response,ensure_ascii=True)+'\n')
            outstream.flush()
    except (ValueError, OSError, TypeError):
        outstream.write('{"status":"unknown","reason":"invalid verifier context"}\n')
        outstream.flush()
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(serve(sys.stdin,sys.stdout))
