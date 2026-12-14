"""List relevant decisions and whether their saved history is usable in a plan."""
import argparse
import json
import sys
from paths import P
from dolt_project import ProjectStore
from save_lock import SaveLock
from product_plan import _decision_inputs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--product', required=True)
    parser.add_argument('--query', required=True)
    args = parser.parse_args()
    if not args.query.strip() or len(args.query) > 500:
        raise ValueError('Use a bounded decision search')
    store = ProjectStore(P.repo, P.project_id)
    if not store.direct:
        raise ValueError('Decision search requires direct Dolt storage')
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        head = store.git('rev-parse', '--verify', 'HEAD').stdout.strip()
        saved = store.native.snapshot(store.point_at(head))
        working = store.native.working_snapshot()
        rows = []
        for row in sorted(working['decisions'], key=lambda item: item['id'], reverse=True):
            searchable = ' '.join(str(row.get(key) or '') for key in ('goal', 'text', 'ref'))
            if args.query.casefold() not in searchable.casefold():
                continue
            try:
                _decision_inputs({'decisions': [row['id']]}, saved, working)
                ready = True
            except ValueError:
                ready = False
            rows.append({'id': row['id'], 'goal': row['goal'], 'scope': row['scope'],
                         'status': row['status'], 'text': row['text'], 'ref': row['ref'], 'planReady': ready})
            if len(rows) == 30:
                break
    result = json.dumps({'product': args.product, 'decisions': rows,
                         'planReadyMeans': 'saved accepted decision with matching valid history; '
                                           'scope applicability still needs contextual review'}, ensure_ascii=False)
    if len(result) > 50000:
        raise ValueError('Narrow the decision search to review complete records')
    print(result)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
