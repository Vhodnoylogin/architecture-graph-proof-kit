# Concurrent journal transactions

For a direct, activated package, start a workspace task before writing. Use the
current CODEX_THREAD_ID and select AGPK_TASK_ID when one chat owns multiple tasks.
The normal proposal and graph-result clients submit automatically. For a linked pair,
prepare a single JSON request outside the journal.

```json
{"product":"alpha","id":"review-one",
 "proposal":{"goal":"durability","text":"Retain previous checkpoints","source":"review-one"},
 "observation":{"subject":"alpha","commit":"REPLACE_WITH_FULL_PRODUCT_SHA","summary":"Observed a replay"}}
```

Run workspace.py --project demo --task alpha --input request.json transaction
to prepare, then repeat with --apply. A proposal or observation can stand alone.
The original request and task instance identify the operation. Always retry with
the same ID and payload. IDs returned for decisions and events are decimal strings.
A receipt under knowledge/transactions binds the changes to the task, session digest,
product, parent Git commit and Dolt revision. A receipt confirms persistence only.
The W4 preflight, acceptance, owner policy, critics and product gates remain separate.

For a competing feature title use {"id":"rename","product":"alpha","title":{"feature":"alpha-api","value":"New title"}}.
The coordinator compares the original feature with the current one. Preserve a losing
draft with {"product":"alpha","withdraw":"TOKEN","reason":"Keep current title"}
via the same command with --apply. Never withdraw an in-flight or published operation.
Resume with a revised plan and a new operation ID if required.

## Upgrade and recovery

Rehearse the package upgrade on a restored copy. Verify the Git/Dolt pair, project
roster, hooks and active route. Drain legacy writers before migration. Under the
project lock a dirty old database is copied, checked against both draft hashes
and stashed. Review local/retained-journals/<project>/<staged>-<working>/retained.json
and its repository. Compare working_snapshot AND graph_snapshot with the saved
revision, including event and edge rows. The backup also retains extension tables.
Recover attribution from original requests and receipts. Keep unknown rows separate.
No automatic retrospective ownership or approval. For rollback finish pending
transactions, retain private intents and both database copies, restore the old
package with the exact prior pair in an isolated directory.

Only the final publication uses the project writer and save lock. Git commits
use --only. An interrupted publication is resumed from the local pending record
by the next task start, transactional write or ordinary save. The graph is read back
before clearing the record. Writers must cooperate with SaveLock. Manual database
edits, raw SQL, legacy clients without a managed session, arbitrary table changes
and direct file writes do not get per-task attribution. The marker and intents must
survive on disk. Losing the machine before Git publication requires recovery data.

## Evidence

Run python docs/development/parallel_check.py <new-short-scratch-directory>
from a committed checkout with the pinned Dolt executable installed. This creates
a local package, two products and disposable native journals. The legacy control
uses two proposals, two events, two observations and two edges in a common root.
Inspect the output before retiring the scratch directory. ParallelSave.lean proves
key isolation, idempotence, preservation of approval flags, commutation, conflict
detection and abstract recovery under successful transitions. It does not prove
the Python, filesystem or database implementation.
