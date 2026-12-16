# Workflow entry evidence

The incident counts and individual product histories are owner-supplied observations.
The source diagnosis compares 6434884 and 4ac99eb. In both revisions a workspace
accepted an objective and an optional plan without product proof. observe_work
returned early for any active task. plan_admission was used in controlled routes,
while ordinary client edits reached telemetry. The old Codex adapter explicitly
allowed edits during proof preparation. Delivery and verification operated later.
The incident does not establish what an agent believed or whether it intended to
bypass the workflow. Repeating a prompt or improving context delivery alone cannot
establish ordering.

The authority for product policy is the project branch. The primary agent owns
requirements, impact, architecture and independent review. The plan verifier checks
approved inputs and dependency scope. The workspace binds checks to a task owner,
baseline, checkout and product. PreToolUse evaluates concrete targets. The monitor
can report an observable change made outside these routes. The source graph,
verified test runner, independent review and product gate retain their separate
post-implementation responsibilities. Only the checked model can create a normal
receipt. Unverified history is append-only evidence of incomplete verification.

## Model and reproducibility

Before implementing, run Lean on WorkflowEntry.lean and evaluate workflow-entry.smt2
with the pinned Z3 interpreter via Z3_eval_smtlib2_string. Lean checked both theorems
and examples. The SMT results were unsat, sat, sat, sat in order. The final query
admits a violating assignment-only mutant. The assumptions are accurate classification
of tools and edits, trusted local records, current scoped inputs and a cooperative
client. The model does not prove those assumptions.

From the source root, use a short disposable TEMP and TMP. Run the following with
the approved local bindings. The integration script builds the committed package
and initializes a disposable Git/Dolt project, with all network remotes disabled.

```text
python docs/development/workflow_entry_controls.py
python docs/development/workflow_entry_check.py --dolt DOLT_EXE --lean LEAN_BINDING_JSON --z3 Z3_PYTHON
```

The integration exercise invokes the installed client hook using Codex event JSON.
The desktop client itself needs user trust. An isolated, untrusted Codex app-server
reported disabled project hooks. No real user session was used. Missing and partial
inventory are simulated while the available solver runs. The broken-runtime case
uses a Python without Z3. Session changes and inventory changes share one test host.
The test does not qualify another physical workstation, a live migration, independent
model reviews or a full release. The explicit monitor controls include out-of-band
source edits, draft commit preservation and retained revision debt. Historical debt
remains visible after later qualification. There is no automatic history rewrite.

## Local results

Installed candidate 2e49353991fee39dcd28ded1ecabf1defcd40a84 passed package
genesis and 29 checks. The source integration fixture was unchanged in the
following report commit. Fourteen standalone controls passed, including the
128-input decision table. A separate targeted regression run on e1f4587 passed
139 tests across supervisor, adapters, plans, architecture, test efficacy,
session routing and workspace lifecycle. The later retention fix has a dedicated
standalone control. No complete seven-stage qualification was run.
