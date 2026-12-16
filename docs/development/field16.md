# Project journal and admission checks

A project journal (проектный журнал) is the durable record of a single chat project.
Keep its coordinating graph, adopted procedures and evidence under projects/<id>/.
Publish only that subtree to a shared catalog. Installation and local routes stay separate.

| Observation | Decision and check |
| --- | --- |
| Ordinary task is insufficient | workflow_entry.preflight and workflow_client.enforce use the enrolled workflow. workflow_entry_controls.py checks drafts, W2 and missing proof. Arbitrary external edits are observable at subsequent inspection, not intercepted universally. |
| Concurrent enrollment | product_baselines_check.py uses one batch, independent pins, four W4 plans, seven W2 and a shared contract. Owner summaries compare signed inputs. Send long decision IDs as decimal strings. |
| Mixed working set | parallel_check.py reproduces unowned drafts and checks retention, replay and isolation. task_journal rechecks staged and working roots. Direct SQL cannot assign ownership retroactively. |
| Raw literal or import error | test_field16.py and field16_import.py distinguish source tokens, failed loading and exact module location. A missing parent source is new, not verified. |
| Client observation | session_route_check.py tests first-tool ordering. journal_field_check.py covers stale and missing sources and a foreign generation. No Desktop trust follows from synthetic input. |

## Native contract

Use cpp-locked-read-v1 with the exact dedicated declarations and cases in field16_native.py.
The read callback observes lock protocol, identifier, invocation count and returned bytes.
An empty allowed response still requires a read. The Lean efficacy model observes a binary
predicate. Field16.lean proves abstract implications. Neither proves the C++ memory model,
real synchronization or complete C++23 parsing. Macros, overloads and arbitrary ABI adapters
need separate qualification. Historical scalar tests retain their C++17 compiler mode.

## Adoption

Use a clean pinned candidate on a disposable copy first. Save Git and Dolt together,
preserve the previous package, bindings and client receipts. Run workflow-readiness,
review changed inputs, reissue changed plans under fresh IDs and run preflight from the
clean parent. Never overwrite signed reviews. Refresh the graph and compare the journal
SHA and product pins in monitor. Recheck a normal client turn, including the first tool
and completion. Keep the active install unchanged until qualification. On failure use
the previous package and its matching saved pair in a separate recovery root, reconcile
newer drafts before switching back. No published history rewrite is required.
