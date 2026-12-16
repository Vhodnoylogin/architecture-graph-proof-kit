# Assignment and migration acceptance

At 0ddac7f, the local worker audit ran 1,290 scenarios. Seven additional
inline_check.py tests use disposable Git repositories with a fixture writer,
mocked workspace scope and local journal graph readback. They check a preview
without writes, one parent commit, active parent, replay, changed product,
incomplete Boolean premises and attachment of a child check.

workspace_upgrade_selftest.py ran separately with --previous-commit 5ba6349
and --relocate. Both prepared independent roots, preserved staged, untracked
and working Git changes and native Dolt drafts, rejected late changes,
switched, reread product context, recovered the acknowledgement and rolled
back. Both fixtures were removed. Relocation retained the original lock and
HEAD. Product checkouts were independently prepared. No running desktop
thread was rebound by these tests.

## Outstanding integration checks

* A pre-existing client may still load an older project-specific router by
  thread ID. Without a registered route, session_issue cannot infer which
  of two valid installations the user selected. Treat desktop cutover as
  unverified until an existing thread reports the destination working
  directory, instructions, hook target, journal and product pins before
  its first tool call. A successful CLI readback alone is insufficient.
* A saved observation and an authorized delivery record have different
  meanings. Check delivery readiness early and preserve the ability to
  save drafts. Review of an existing candidate should account for the
  complete previous-release-to-tip change set and label retrospective
  evidence explicitly. Never backdate a plan or infer release approval
  from an observation.

## Concurrent checkpoint rehearsal

Run python -B docs/development/concurrent_checkpoints.py with --dolt,
--z3-python, --scratch-root and a fresh --result outside the repository.
Use a short local scratch path with space for the packaged Git/Dolt fixture.
The fixture starts nine sessions before allowing any to finalize. Eight use
disjoint product repositories. The ninth reads and writes only the journal.
The writer lock serializes publication. At 6177647 all nine task receipts
matched separate Git commits. Product readers independently resolved their
own journal links. A journal reader resolved the ninth verified report.
The Dolt pin was unchanged. This leaves overlapping checkout writes and
concurrent edits to shared Dolt rows outside the demonstrated scope.
