"""Observe delivered chat lifecycle events and guard explicit native product edits."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cycle_supervisor as monitor


def deny(reason):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                   'permissionDecisionReason': reason}}


def handle(repo, project, client, data):
    event = data.get('hook_event_name')
    if event == 'PreToolUse':
        remedy = monitor.pre_edit(repo, project, client, data)
        if not remedy:
            return {}
        return deny(remedy)
    remedy = monitor.client_event(repo, project, client, data)
    if not remedy:
        return {}
    if event in {'SessionStart', 'UserPromptSubmit'}:
        return {'systemMessage': remedy,
                'hookSpecificOutput': {'hookEventName': event, 'additionalContext': remedy}}
    return {'systemMessage': remedy}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--client', choices=('codex', 'claude'), required=True)
    parser.add_argument('--pre-edit', action='store_true')
    args = parser.parse_args(argv)
    edit = args.pre_edit
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise ValueError('Hook event must be an object')
        event = data.get('hook_event_name')
        edit = edit or event == 'PreToolUse'
        if args.pre_edit and event != 'PreToolUse':
            raise ValueError('Missing managed editor hook event')
        output = handle(args.journal, args.project, args.client, data)
    except (ValueError, OSError, RuntimeError, SystemExit, sqlite3.Error, subprocess.SubprocessError):
        reason = 'AGPK supervisor cannot verify the edit or observation. Check architecture-supervisor.py status.'
        output = deny(reason) if edit else {'systemMessage': reason}
    print(json.dumps(output, ensure_ascii=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
