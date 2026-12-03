"""Reject hosted invocation of machine-local project computations."""
import os


def require_local_execution():
    for name in ('GITHUB_ACTIONS', 'CLAUDE_CODE_REMOTE'):
        if os.environ.get(name, '').strip().lower() in {'true', '1'}:
            raise ValueError(f'Run project computations on the working machine. Hosted environment: {name}')
