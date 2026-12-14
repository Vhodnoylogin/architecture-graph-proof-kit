"""Register or inspect scoped qualification and dependency review on this machine."""
import argparse
from importlib import import_module
import json
from pathlib import Path
import subprocess

import dependency_graph as graph
from dolt_project import ProjectStore
from local_execution import require_local_execution
import product_validation as validation


graph_cli = import_module('dependency-graph')
product_cli = import_module('product-development')
REPO = graph_cli.REPO


def register(store, pid, args):
    read = lambda name: validation.working_reader(REPO, name)
    name = args.record.absolute().relative_to(REPO).as_posix()
    record, digest = validation.read_record(read, pid, name)
    expected_product = getattr(args, 'expected_qualification_product', None)
    if expected_product is not None and (
            record['kind'] != 'qualification' or record['product'] != expected_product):
        raise ValueError('Supply a qualification for the exact selected product')

    def check(before_nodes, before_edges, *_):
        if validation.read_record(read, pid, name) != (record, digest):
            raise ValueError('Product check files changed during registration')
        nodes = graph.validate(before_nodes, before_edges)
        provider = validation.check_scope(record, nodes, before_edges, require_current_pin=True)
        consumer = product_cli.checkout_info(args.product_checkout, nodes[record['product']], record['commit'])
        if consumer['dirty'] or consumer['commit'] != record['commit']:
            raise ValueError('Run the consumer check from its exact clean product checkout')
        if provider is not None:
            if args.provider_checkout is None:
                raise ValueError('A dependency review requires the exact provider checkout')
            commit = record['dependency']['providerCommit']
            info = product_cli.checkout_info(args.provider_checkout, provider, commit)
            if info['dirty'] or info['commit'] != commit:
                raise ValueError('Record the provider revision from its exact clean checkout')

    result = graph_cli.apply(store, validation.edit_for(record, digest), validate_edit=check)
    return {**result, 'observation': record['id'], 'outcome': record['outcome'], 'scope': record['scope']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    put = commands.add_parser('record', help='add the exact check receipt to the working graph')
    put.add_argument('record', type=Path)
    put.add_argument('--product-checkout', type=Path, required=True)
    put.add_argument('--provider-checkout', type=Path)
    put.add_argument('--expected-qualification-product')
    for name in ('show', 'qualification'):
        read = commands.add_parser(name, help='read exact checks from a saved Git and Dolt pair')
        read.add_argument('product')
        read.add_argument('source', help='exact product Git SHA')
        read.add_argument('--commit', default='HEAD', help='exact journal Git SHA or HEAD')
    read.add_argument('--feature', required=True)
    read.add_argument('--scenario', required=True)
    read.add_argument('--scope', choices=('offline', 'live'), required=True)
    read.add_argument('--environment', action='append', required=True)
    args = parser.parse_args(argv)
    try:
        require_local_execution()
        pid, _ = graph_cli.active_project(REPO)
        store = ProjectStore(REPO, pid)
        if args.command == 'record':
            result = register(store, pid, args)
        else:
            if not graph.COMMIT.fullmatch(args.source):
                raise ValueError('Use a full product source SHA')
            result = validation.saved_checks(REPO, pid, store, args.commit, args.product, args.source)
            if args.command == 'qualification':
                result['qualification'] = validation.qualification_status(
                    result['checks'], args.feature, args.scenario, args.scope, args.environment)
        print(json.dumps(result, ensure_ascii=True, separators=(',', ':')))
        return int(args.command == 'qualification' and not result['qualification']['ready'])
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        message = ('Required Git repository or commit is unavailable in the selected checkout'
                   if isinstance(exc, subprocess.CalledProcessError) else str(exc))
        print(json.dumps({'status': 'error', 'detail': message}, ensure_ascii=True))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
