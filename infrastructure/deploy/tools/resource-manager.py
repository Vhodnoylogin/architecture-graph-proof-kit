"""Inspect the shared resource queue or run one explicit local workload in it."""
import argparse
from dataclasses import asdict
import json
import subprocess
import sys

from host_resources import snapshot
from resource_manager import Resources, host_state, reconcile, run, tickets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    status = commands.add_parser('status', help='show capacity and recent durable tickets')
    status.add_argument('--limit', type=int, default=30)
    native = commands.add_parser('run', help='queue one trusted local command')
    native.add_argument('--tool', required=True)
    native.add_argument('--project-id')
    native.add_argument('--cpu-slots', type=int, required=True)
    native.add_argument('--ram-mib', type=int, required=True)
    native.add_argument('--vram-mib', type=int, default=0)
    native.add_argument('--gpu')
    native.add_argument('--timeout', type=float)
    native.add_argument('argv', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.action == 'status':
            reconcile()
            print(json.dumps({'stateRoot': str(host_state()), 'capacity': asdict(snapshot(query_gpus=True)),
                              'tickets': tickets(limit=args.limit)}, indent=2))
            return 0
        argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
        result = run(args.tool, argv, project_id=args.project_id, timeout=args.timeout,
                     resources=Resources(args.ram_mib, args.cpu_slots, args.vram_mib, args.gpu))
        print(f'AGPK resource ticket: {result.resource_ticket}', file=sys.stderr)
        return result.returncode
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'AGPK resource manager: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
