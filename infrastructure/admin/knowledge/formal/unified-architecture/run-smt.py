"""Replay the architecture SMT checks with the pinned Z3 Python environment."""
from itertools import pairwise
from pathlib import Path
import re
import sys

from z3 import Context, get_version_string
from z3.z3core import Z3_eval_smtlib2_string


MODELS = ('ScopeAndCleanup.smt2', 'merge.smt2', 'knowledge.smt2', 'tool-placement.smt2',
          'native-attachment.smt2', 'release-qualification.smt2', 'package-adoption.smt2', 'upgrade-rehearsal.smt2',
          'package-name.smt2', 'isolated-workflow-feedback.smt2', 'local-agent-roles.smt2',
          'resource-admission.smt2', 'cycle-supervisor.smt2', 'pre-edit-admission.smt2', 'architecture-read-admission.smt2',
          'requirements-authority.smt2', 'local-product-identity.smt2', 'existing-git-hook-preservation.smt2',
          'five-chat-foundation.smt2', 'chat-preparation.smt2', 'session-copy-isolation.smt2',
          'project-adapter.smt2', 'worker-journal-lock.smt2', 'graph-view-preview.smt2',
          'graph-metadata-publication.smt2', 'native-plan-replay.smt2', 'native-oracle-header.smt2',
          'private-verifier-dispatch.smt2', 'codex-advisory-hook.smt2', 'advisory-workflow.smt2',
          'chat-graph-observation.smt2', 'draft-recovery.smt2', 'dependency-compatibility.smt2')
ECHO = re.compile(r'^\(echo "([^"\r\n]+)"\)$', re.MULTILINE)
EXPECTATION = re.compile(r'\| expected (sat|unsat)$|\[(sat|unsat)\]$|^[A-Z]\d+ (SAT|UNSAT) - ')


def expectation(label):
    match = EXPECTATION.search(label)
    if not match:
        raise SystemExit(f'SMT check has no declared expectation: {label}')
    return label, match[match.lastindex].lower()


def verify(model, log_directory):
    source = model.read_text(encoding='utf-8')
    context = Context()
    output = Z3_eval_smtlib2_string(context.ref(), source)
    (log_directory / (model.name + '.log')).write_text(output, encoding='utf-8')
    expected = [expectation(label) for label in ECHO.findall(source)]
    actual = [(label, answer) for label, answer in pairwise(output.splitlines())
              if answer in ('sat', 'unsat', 'unknown')]
    if not expected or actual != expected:
        raise SystemExit(f'{model.name}: expected {expected!r}; returned {actual!r}')
    print(f'{model.name}: {len(actual)} checks matched')


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python run-smt.py <log-directory>')
    if get_version_string() != '4.16.0':
        raise SystemExit('Run with the pinned Z3 4.16.0 Python environment')
    log_directory = Path(sys.argv[1]).resolve()
    log_directory.mkdir(parents=True, exist_ok=True)
    for name in MODELS:
        verify(Path(__file__).with_name(name), log_directory)


if __name__ == '__main__':
    main()
