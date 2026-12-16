"""Run the separate local agent that checks observable AGPK workflow events."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import time

import cycle_supervisor as monitor


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('enable', 'status', 'scan', 'chat-activity', 'observations'):
        command = commands.add_parser(name)
        command.add_argument('--journal', type=Path, required=True)
        command.add_argument('--project', required=True)
        command.add_argument('--host-state', type=Path)
    watcher = commands.add_parser('watch', allow_abbrev=False, help='Periodic scans only on explicit user request')
    watcher.add_argument('--user-requested', action='store_true', required=True,
                         help='Confirm the user explicitly requested recurring observation')
    watcher.add_argument('--host-state', type=Path)
    stop = commands.add_parser('stop')
    stop.add_argument('--host-state', type=Path)
    commands.choices['enable'].add_argument('--adapter', choices=('codex', 'claude'))
    obs = commands.choices['observations']
    obs.add_argument('--target')
    obs.add_argument('--action',choices=['suspend','resume'])
    obs.add_argument('--apply',metavar='PREVIEW')
    args = parser.parse_args(argv)
    root = args.host_state or monitor.host_state()
    try:
        if args.command == 'observations':
            print(json.dumps(monitor.observations(args.journal,args.project,root=root,
                  target=args.target,action=args.action,preview=args.apply)))
            return 0
        if args.command == 'stop':
            monitor.request_stop(root)
            print(json.dumps({'supervisor': 'stopping'}))
            return 0
        if args.command == 'watch':
            from resource_manager import singleton

            with singleton('cycle-supervisor', root):
                monitor.begin_explicit_watch(root)
                while not monitor.stop_requested(root):
                    try:
                        monitor.service_tick(root)
                    except (OSError, sqlite3.Error) as error:
                        print(f'Supervisor scan failed: {error}', file=sys.stderr, flush=True)
                    time.sleep(monitor.INTERVAL)
            return 0
        if args.command == 'enable':
            if args.host_state and args.adapter and args.host_state.resolve() != monitor.host_state():
                raise ValueError('Set AGPK_HOST_STATE for both the client and installer to use a non-default shared state')
            if not (args.journal / 'projects' / args.project / 'AI.md').is_file():
                raise ValueError('Select the working journal with its project map')
            monitor.enable(args.journal, args.project, root=root)
            if args.adapter:
                monitor.configure_client(args.journal.resolve(), args.project, args.adapter)
        if args.command == 'scan':
            monitor.service_tick(root)
        if args.command == 'chat-activity':
            from chat_activity import report
            print(json.dumps(report(args.journal, args.project, root=root), ensure_ascii=True))
            return 0
        print(json.dumps(monitor.status(args.journal, args.project, root=root), ensure_ascii=True))
        return 0
    except BlockingIOError:
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f'Architecture supervisor: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
