"""Preview reviewed display groups at one historical Git/Dolt checkpoint."""
import argparse
from collections import defaultdict
from importlib import import_module
import json
from pathlib import Path
import sys
import subprocess

DEPLOY = Path(__file__).resolve().parents[2] / 'deploy' / 'tools'
sys.path.insert(0, str(DEPLOY))
import dependency_graph as graph
from dolt_project import HASH, ProjectStore
from federated_graph_view import digest, eligible_nodes, indexed_groups


def preview(project, revision, pin, rows, edges, review=None, expand=None):
    if not (isinstance(project,str) and graph.ID.fullmatch(project)
            and isinstance(revision,str) and graph.COMMIT.fullmatch(revision)
            and isinstance(pin,str) and HASH.fullmatch(pin)):
        raise ValueError('Use an exact project ID, full Git commit and full Dolt checkpoint')
    nodes = graph.validate(rows, edges)
    edges = sorted(edges, key=graph.edge_key)
    source_nodes = [nodes[key] for key in sorted(nodes)]
    snapshot = {'project':project,'journalCommit':revision,'doltCommit':pin,
                'graphSha256':digest({'nodes':source_nodes,'edges':edges})}
    eligible = eligible_nodes(nodes, edges)
    if review is None:
        if expand is not None:
            raise ValueError('Select a reviewed group for expansion')
        return {'snapshot':snapshot,'eligible':[nodes[key] for key in sorted(eligible)],
                'reviewTemplate':{'version':1,'snapshot':snapshot,'keepVisible':[],'groups':[]}}
    groups, placement = indexed_groups(review, snapshot, nodes, eligible)
    review_hash = digest({'snapshot':snapshot, 'groups':groups, 'placement':placement,
                          'keepVisible':sorted(review['keepVisible'])})
    if expand is not None:
        if expand not in groups:
            raise ValueError('The selected group is absent from this review')
        selected = {key for key, container in placement.items() if container == groups[expand]['id']}
        return {'snapshot':snapshot,'reviewSha256':review_hash,'group':groups[expand],'nodes':[nodes[key] for key in sorted(selected)],
                'edges':[edge for edge in edges if selected.intersection((edge['source_id'],edge['target_id']))]}
    bundles = defaultdict(list)
    visible_edges = []
    for edge in edges:
        relation, source, target = graph.edge_key(edge)
        if source in placement or target in placement:
            bundles[relation, placement.get(source,source), placement.get(target,target)].append(edge)
        else:
            visible_edges.append(edge)
    return {'snapshot':snapshot,'reviewSha256':review_hash,'nodes':[n for n in source_nodes if n['id'] not in placement],
            'groups':[groups[key] for key in sorted(groups)], 'edges':visible_edges,
            'edgeBundles':[{'relation':relation,'from':source,'to':target,'count':len(original),
                            'edgesSha256':digest(original)} for (relation,source,target),original in sorted(bundles.items())]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--review', type=Path)
    parser.add_argument('--expand', metavar='GROUP_ID')
    args = parser.parse_args(argv)
    cli = import_module('dependency-graph')
    try:
        repo = args.journal.resolve(strict=True)
        if not graph.COMMIT.fullmatch(args.commit) or cli.commit_sha(repo,args.commit) != args.commit:
            raise ValueError('Use an existing full Git commit, not a moving ref')
        project, _ = cli.active_project(repo)
        pin = cli.git_pin(repo,project,args.commit)
        store = ProjectStore(repo,project)
        # The ordinary working-store readiness helper can initialize storage.
        # A historical SELECT needs only an already initialized local repository.
        if (not (store.native.repo/'.dolt').is_dir()
                or not (store.native.home/'.dolt/config_global.json').is_file()):
            raise ValueError('An initialized local Dolt repository and configuration are required')
        rows, edges = store.native.graph_snapshot(pin)
        review = graph.parse(cli.bounded_file(args.review)) if args.review is not None else None
        result = preview(project,args.commit,pin,rows,edges,review,args.expand)
        print(json.dumps(result,ensure_ascii=True,sort_keys=True))
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        print(json.dumps({'status':'error','detail':str(exc)},ensure_ascii=True),file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
