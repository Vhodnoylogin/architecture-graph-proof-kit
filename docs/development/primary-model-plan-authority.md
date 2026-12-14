# Task-scoped primary-model preparation authority: disabled prototype

Status: development only, not qualified or installed. `authority-enroll` refuses all
requests; existing primary assignment configurations and primary receipts cannot admit
plans. Bounded decision recording refuses `accepted`. These paths remain closed until
independent review and full local end-to-end qualification. The ordinary owner-commit
and signed modes remain in force.

The owner has already given a general assignment in an existing conversation. A future
implementation must use that actual instruction where applicable, without requesting a
new approval. Its source conversation can differ from the consumer conversation. The
coordinator interprets the instruction and its scope; a textual match proves neither
semantic applicability nor user intent.

## Source and consumer binding

The disabled `assignment_source.py` prototype finds exactly one local Codex session by its
source thread UUID. It verifies matching `session_meta` identifiers, one exact `msg_<uuid>`
record of type `message` and role `user`, and a contiguous exact quote in a single direct
`input_text` item with matching `user.text` provenance metadata. Images and explicitly
typed attachments are ignored as sources of instructions; missing or ambiguous provenance
is refused. The deterministic evidence hashes the direct user text and quote. It includes a
separate consumer session, project, product, absolute checkout, exact plan digest and product
commit. Several owner messages can be bound independently to the same consumer task;
every source must verify. Replaying against different source text or any changed consumer field fails.

The caller must obtain consumer identity from the trusted client hook and compute the plan
digest from verified bytes. Those inputs cannot be accepted as untrusted command arguments.
The helper proves only what is present in the same-account local session store; it is not
cryptographic authentication, a platform signature, or proof that a quote authorizes the
task. The coordinator reviews the entire source and subsequent corrections, determines
applicability, and observes the owner's restrictions. The binding describes that assessment
as the coordinator's judgment, not the owner's approval of generated files. An assignment
for one task must not automatically admit a different plan, chat or checkout. Delegation
between sessions requires a separately verified, task-specific handoff.

Before activation, test actual Codex event identity, durable message IDs, user-role records,
source and consumer threads, changed and forged messages, duplicate sessions, stale plans,
checkout revisions, retries, trust boundaries and any platform privacy constraints. If a
reliable verified source is unavailable, do not silently substitute a caller-supplied UUID.
The separate historical replay rechecks saved artifact hashes, referenced owner bytes and
source records without an active session. It does not authenticate who issued a receipt,
prove semantic permission, or grant admission.

## Owner constraints

A prospective conservative mode must preserve the existing owner baseline without
substitution: every preexisting entry and its referenced documents and sources must remain
byte-identical to that pinned snapshot, while new model-prepared artifacts are identified
separately. Do not present those new artifacts as owner-approved. The coordinator considers
applicability of the preserved constraints using task context; no proof of relevance of all
owner entries to every task is required. Mechanical preservation of the bytes cannot itself
prove semantic compliance or completeness of that assessment.

This policy must validate saved, working and staged states and repeat on replay without
allowing omission or replacement of a baseline entry. It must also handle source files shared
across products, additions to requirements, drift, deletion and concurrent changes. Signed
authority remains independently verified and must never be silently downgraded. The exact
implementation, negative cases, real two-chat operation and reviewed package remain pending.

The current plan fingerprint applies `requirementsCommit` to the manifest, selected
requirement sources, contract and architecture model together. Consequently an agent's
new contract or model cannot pass if it did not exist in the owner's old commit. Simply
using the new journal HEAD for `requirementsCommit` would remove the old baseline check.
The experimental collector instead checks the original owner commit and records distinct
hashes for technical additions, but it is not connected to plan admission. A disposable
Git/Dolt test demonstrates both the failure of the current owner-pin check on new files
and preservation of the old owner entries when technical files are added.

A qualified implementation needs distinct provenance for the unchanged owner baseline
and for the agent-prepared plan and technical inputs. It must bind the exact source,
consumer and task from a trusted hook, revalidate the saved decision and graph, and run
the existing W4 checks; a verified quote alone cannot authorize a task. It must also
recheck both baselines across proof execution and historical replay. The existing
candidate, negative and proof inputs can be hashed from working files, so they must not
be described as all belonging to a saved technical commit unless each file has separately
been checked against that commit. Plan receipt validation, saved-architecture verification,
and product gate replay must all understand the distinct provenance before activation.
Signed authority must remain a separate mode. Changes to these paths require tests for
old-owner tampering, technical-input drift, concurrent sessions and subsequent corrections.

The disconnected `experimental_split_plan.py` prototype combines these checks and the
existing W4 prover, and the ordinary saved-input and saved-architecture gates explicitly
reject its receipts. Its Codex-only experiment requires the source thread to match the
observed consumer session, binds a digest of that session's ordered user history, and
compares the latest recorded `UserPromptSubmit` generation before and after preparation.
It hashes attachment context without interpreting it as an instruction. This detects
changes that arrive between snapshots, but does not lock the Codex writer or prove that
no message arrived after the final comparison. Coordinator review is still responsible
for the meaning and applicability of the full conversation and later corrections.

After a later user message, `rebind_same_task` can reuse a previously passed receipt
without rerunning Lean or Z3 only when the coordinator judges the task unchanged, the
original receipt matches that session's supervisor event, the old history remains a
prefix and the proof inputs remain unchanged. It is experimental and cannot grant edits;
changed or uncertain tasks need a new plan. Before use in any product gate, the trusted
hook identity, event delivery, race boundary, durable reassessment and independent
end-to-end behavior need qualification. This mode must not silently bypass signed authority.

`accepted` owner decisions additionally need a real source and explicit, bounded task
attribution. A model's proposed decision must remain a proposal and cannot be presented
as an owner decision. Source provenance and the coordinator's semantic judgment are
distinct facts, even when both refer to the owner's existing instruction.
