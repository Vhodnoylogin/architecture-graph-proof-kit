"""Observe delivered chat lifecycle events and guard explicit native product edits."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cycle_supervisor as monitor


def handle(repo, project, client, data):
    event = data.get('hook_event_name')
    if event == 'PreToolUse':
        remedy = monitor.pre_edit(repo, project, client, data)
        if not remedy:
            return {}
        return {'hookSpecificOutput': {'hookEventName': event, 'permissionDecision': 'deny',
                                       'permissionDecisionReason': remedy}}
    remedy = monitor.client_event(repo, project, client, data)
    if not remedy:
        return {}
    if event in {'SessionStart', 'UserPromptSubmit'}:
        return {'systemMessage': remedy,
                'hookSpecificOutput': {'hookEventName': event, 'additionalContext': remedy}}
    return {'systemMessage': remedy}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--client', choices=('codex', 'claude'), required=True)
    args = parser.parse_args()
    try:
        data = json.load(sys.stdin)
        output = handle(args.journal, args.project, args.client, data) if isinstance(data, dict) else {}
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError):
        output = {'systemMessage': 'AGPK supervisor is unavailable. Check architecture-supervisor.py status.'}
    print(json.dumps(output, ensure_ascii=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
