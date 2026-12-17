# Profile class, snapshot and execution

The developer edits profile_class.py, the versioned composition rules and defaults.
The lead selects classes at deployment. The client reads the journal snapshot through
role_profiles.parse and role_contract.py without recompiling it against current defaults.
Projects own their decisions and revisions. A revision never silently replaces a pinned plan.

Run profile_bundle.py --project ID --role-profile indie --journal PATH --commit SHA
--out STAGE. Optionally add --customize FILE with e.g.
`{"verifier":{"minimum":1,"reason":"Changes require a checked model","add":[]}}`.
Repeat with --verify. Review the staged digest, differences and reasons. Adopt by saving
the reviewed role-plan.json with state adopted and accompanying reasons in the project
architecture folder through normal journal save. Preserve prior revisions. Use
--replace-role-digest for a successor. Installation alone confers no owner authority.

## Host adapters

After tool qualification bind a project-local state/role-executors.json outside Git.
The local operator controls this file as executable configuration. Do not import it
from a journal. The top-level project and digest match the adopted plan. Each executors
entry describes a fixed native adapter, for example

    {"id":"checker","identity":"reviewed-checker-1","position":"formal-tool",
     "capabilities":["check-model"],"path":"/absolute/bin/checker",
     "sha256":"<binary SHA256>","args":["--stdin"],"resources":{"cpu_slots":1,"ram_mib":512},
     "qualification":"local known-answer receipt reference"}

Prefer toolRole (a qualified tool-roles id) in place of path, sha256, resources and qualification. The dispatcher rechecks its receipt, capability set and hub budget. Pin any adapter scripts using files, a map from absolute path to SHA256.

Use a distinct identity per independent executor. Review the entire invocation, dependencies,
resource budget and supported task format. Never register an interpreter that executes
untrusted stdin. A qualification label records operator judgment and cannot prove independence.
A live lead or provider reviewer may reserve a seat for this task only with sessionOwner
and instance from its task record instead of native launch fields. This covers availability
for other operations only. It cannot satisfy a requested launch or certify a review.

After start and planning, run workspace.py --project ID --task TASK --input JOBS role-run
to preview, then add --apply. Example input `{"jobs":{"verifier":"<model>"}}`.
Free delegation also requires delegate set to true. Each task is plain UTF-8 stdin.
Each selected adapter receives only its assignment. Use explicit read-only adapters
for graph and history queries. For AI roles bind the client or local model's reviewed
noninteractive adapter. External transmission requires permission. The launcher never
adds credentials or installs models. Missing seats prevent the batch from starting.
Small profiles prefer cheaper instances within the same position. The host queue
checks live resources and rechecks bindings before launch. Runs are sequential.
Outputs return to the caller. Local state/role-runs stores input/output hashes,
exit codes and tickets. Complete means successful process exits. Inspect results,
preserve evidence and apply independent workflow checks before accepting work.
Review prior events before retrying a partial run. No automatic side-effect retries.

## Automatic plans

The machine registry may reserve the current chat with currentLead true, position
lead-model and capabilities ["decide"]. With local autoPlan ["critic","routine"]
(or a subset), workspace start or resume with a nonempty plan runs those roles.
Only configure external transmission with project consent. Provider entries require
allowProvider true. Their input is the plan text with a role instruction. Treat replies
as untrusted advice. Do not put secrets in a plan. A project journal cannot opt in.
Use protocol codex-jsonl and exactly ai_executor.CODEX for Codex, or text-utf8
for a reviewed plain model adapter. Use dedicated, isolated model endpoints.
A read-only process can still read files. Event validation detects unexpected tool
use after execution and is not a sandbox. The wire decoder requires a single
completed final answer. A text adapter is responsible for its own failure semantics.
Results are local in state/role-runs. The same task instance, plan and registry
reuse a record. After interruption inspect the record and explicitly use role-run
to retry. Changing registration or the plan starts a new batch. Automatic feedback
neither accepts work nor substitutes for proofs. Supply the model to the separately
qualified verifier job. Lead decisions and free delegation remain explicit.

For failed or interrupted plan batches, inspect prior receipts before
resume with the same plan and retryPlan true. This retries the whole batch,
including any earlier successful requests. A complete batch is never retried.
