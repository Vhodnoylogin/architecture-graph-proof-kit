# Product description protocol v1

Adopt per product by committing projects/<id>/architecture/descriptions.json
in the project journal, then refresh the graph and start a new workspace task.

    {"version":1,"products":{"billing":{}}}

An empty map enrolls without field adapters. Existing records, workspaces and
products outside this map keep their prior rules. Start reports descriptions.
W1 through W4 share the additional checkpoint and end checks when enrolled.
W3/W4 keep their independent authority, preflight and proof rules. A description
cannot grant permission. Hooks and supervisor retain existing coverage.
Direct writes outside managed operations are not intercepted by this layer.

Use workspace.py --project ID --task TASK --input FILE --apply description.
Read with product alone to obtain previous (null initially), adapters and history.
Supply product and previous on mutation. Save the returned path with the project
journal after each operation, even a blocked review. Refresh after saving.
The task owner writes one linked JSON stream per instance in
knowledge/descriptions/<product>/<instance>.json. Read from Git for recovery.
Git contains the graph and specification, not a replacement for Dolt data.
Restore the Git journal branch, product commits, matching package and
refs/dolt/projects/<id> or equivalent Dolt backup. Verify the dolt-head pin and
refresh. Restore local session state separately or start a successor task
using the old evidence as input. Never invent a missing owner binding.

For action review see document() and reviews() in test_product_description.py.
Use the original objective as request and a clean product base. Set subject
to the journal assignment ID for automatic Issue acceptance. Include relevant
decisions, pinned dependency products, assumptions, unanswered questions,
and requirement IDs partitioned into backlog and bugs. Report competing
priorities and contradictions as conflicts (pairs of requirement IDs).
Research and description plans use empty paths and specify observable research
checks. Code plans list exact files and justify missing case classes by exclusions.
The coordinator owns the plan, researchers document assumptions, an independent
writer derives each oracle and distinguishing fault from the requirement.
Critics check omissions, assumptions, false positives and negative controls.
Review rows bind the canonical document digest, actor, reason, questions and
findings. Critical or major findings stay open until resolved with resolution.
Record minor accepted risks in assumptions. Use four rounds per check by default
in a plan. Exhaustion leaves it blocked. Revise the document with revisionReason
and repeat checks on new inputs. A counterexample or failure on the same inputs
persists. Use skipped only for unavailable checks and na for justified exclusions.
Unknown remains unresolved. Review statements are attributed declarations.
Actor strings and solver reports do not authenticate people or prove semantics.
No generic natural-language contradiction solver is assumed.

Save the derived spec before code. Bind finish to digest(spec) and commit.
If checkpoint adds a graph observation, finish against the new exact SHA.
Map changed paths to module, symbol, interface and requirement under technical.
Report each result with test digest, commit, status and reason. For passed
include detected fault, journal evidence path and SHA256 of the Git blob.
The JSON artifact contains test digest, commit, runner, command, observed oracle,
fault, actual matching the case's expected string, distinct negative observation and outcome assertion-failed. These are
reported controls. Retain the actual runner receipts and W4 evidence separately.
Use product_test_efficacy for supported Python controls and supported compiler
profiles for C++. Other runtimes need qualified project adapters.
On scope change preserve drafts, return to clean base and revise. Use a new
task for a changed baseline. Never retarget the old acceptance in place.

For field checks inspect the product interface and existing scripts. Select
a reviewed adapter by document.adapter from the product map. Record interface,
scenario, criteria, limitations, environment, stdoutHash and commandHash.
Bind state/interfaces/<product>/<adapter>.json locally with argv. Hash the
canonical pair [native executable SHA256, remaining arguments]. Use only trusted
direct commands with small public output and tracked scripts. Qualify new
adapters against wrong output and stale pins before adopting. The machine binding
is trusted code. The runner checks exit and exact stdout and records a preview.
It cannot prove the command covers other behavior. Never store secrets.
Use field {} for execution or skipped with reason for missing access. Only
non-code work can omit field use as na. See test_description_field.py.
Supply a verified provider first. Exercise a candidate in an isolated consumer
using exact dependency pins. For a proposed change add upgrades[provider]
with previous (old revision) and instance (provider stream ID). Its checked
result must already exist at the journal revision preceding consumer review.
The consumer field run establishes eligibility only. Adopt explicitly through
the existing project acceptance process. Keep the installed version and old consumer until
explicit adoption. This protocol never switches dependency versions.

Changed inputs invalidate the whole scoped review. Resubmit a skipped check on
the same inputs and repeat finish to refresh the derived result. Limited results
can end a task but remain visibly limited and cannot satisfy enrolled Issue
closure. A closed task keeps its historical record. No monitor or timer runs
rechecks. New work needs its own evidence. Review the complete event before
committing, including field output. Nested graph edges are local to the stream.
