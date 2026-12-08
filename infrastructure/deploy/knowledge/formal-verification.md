# Formal verification in a чат-проект

Tags: architecture, knowledge, verification

Use formal verification first for selected durable claims about rules, algorithms and invariants. State the inputs, assumptions and conclusion explicitly. Record observations and source evidence for facts about a live environment, external service or owner decision. The study describes the design and pilot scope. [Formal verification study](../../admin/knowledge/formal-verification-study.md)

## Paths from the session root

| Path from the session root | Contents |
| --- | --- |
| `local/dolt/projects/<id>/repository/` | Direct Dolt projects write decisions, journal, tasks, mail and shared proof evidence here. |
| `local/index/index.db` | Working SQLite for projects using the SQLite backend or the Dolt SQLite projection. |
| `wt-ai-project-meta/projects/<id>/index/db-text/` | Git snapshot for projects on the SQLite backend. |
| `wt-ai-project-meta/projects/<id>/knowledge/formal/` | Versioned claim registry and formal models for the owning project. |
| `local/formal-verification/receipts/` | Optional run records produced by `--save-receipt`. |

The session root is the parent of `wt-ai-project-meta`. Formal verification adds no SQLite tables.
The existing decision references link to the claim, checked revision and evidence. Git restores the
versioned inputs on another machine, where the proof can be replayed. Archive full local receipts
separately if their original run data is needed on that machine.

For a Dolt-backed project the versioned database checkpoint is `index/dolt-head.json` under its
journal. A verified claim and its inputs retain their provenance when a colleague works with the
solver disabled. See [Dolt storage and verification across PCs](dolt-storage.md).

## Install and run

Use Python 3.12 or newer. Run these commands from the checkout that contains `infrastructure/`.

Z3 can run in a shared optional environment. See [tool runtime placement](tool-runtime-placement.md) for Windows, WSL and native Linux configuration.

A local deployment asks whether to install the formal-logic tools on this machine. Yes installs
the runtime and selects `auto`. No selects `off`. The choice is saved in `local/paths.json`.
For a noninteractive deployment, pass `--formal-tools install` or `--formal-tools off` to
`init-project.py`. Running unattended without either flag leaves the setting at the default
and skips the download. Use `--formal-tools install` to enable verification again after choosing off.
[Deployment on a new machine](project-deployment.md)

For a manual workstation installation, run the installer directly.

```text
python infrastructure/deploy/tools/formal-install.py
python infrastructure/deploy/tools/formal-verify.py
```

The installer verifies the Z3 wheel against the dependency lock and installs one runtime in the shared AGPK host toolchain cache per Python version and dependency pin. Previously installed runtimes in `../local/formal-verification/` remain available as a fallback. Repeat the install to restore a missing runtime using the same dependency pin. For an offline install, pass `--wheelhouse /path/to/wheels` with an existing directory containing the pinned wheel for your platform. You can continue using the existing project tools if the solver cannot be installed. [Dependency lock](../tools/formal-requirements.txt)

The verifier selects the active project's journal using the configured project identity and the Git branch. It checks that project's declarations and reports `no-claims` when there are none. The shared pilot checks the declared decision lifecycle in `infrastructure/admin/tools/decision_store.py`.

```text
python infrastructure/deploy/tools/formal-verify.py --shared --commit HEAD --strict
```

Use `--commit HEAD` for a receipt tied to an immutable Git revision. The receipt gives the resolved commit.
An ordinary run can check working-tree inputs while drafting a claim. `--strict` succeeds only when at
least one claim ran and all selected claims were proved. The mode resolves from `--mode`, then
`AI_FORMAL_VERIFICATION`, then local `formalVerification`, with `auto` as the default. Use
`--mode off` to disable a single invocation or `--mode auto` to override a persisted off choice
temporarily. Installing the runtime directly preserves that choice.
In a detached review checkout with no saved project identity, use
`--project-id <id> --claim <id> --commit HEAD --strict --mode auto` with the owning project's commit.

An existing Codex project can refresh its local maps and skills with the existing adapter. From the checkout, replace `my-project` with the configured project ID.

```text
python infrastructure/deploy/tools/codex_harness.py --root .. --project-id my-project
```

## Declare a project claim

For product work, start from an approved requirement and a separate obligation about the
implementation. Review reachability and correspondence before using a model result as evidence
of behavior. Record the formal result and the correspondence check separately.
[Functional specification and verification obligations](../../admin/knowledge/functional-specification.md)

Add a stable claim ID to the canonical knowledge file and create `projects/<id>/knowledge/formal/claims.json`. `knowledge` is relative to the project's journal. Put the model beside the registry and use its filename in `model`.

```json
{
  "version": 1,
  "claims": [
    {
      "id": "retry-bound",
      "knowledge": "knowledge/retries.md",
      "model": "retry-bound.smt2",
      "sources": ["projects/my-project/tools/retry.py"]
    }
  ]
}
```

Use optional `sources` to fingerprint up to eight implementation or evidence files per claim. The
paths start at the checkout root and stay within `infrastructure/` or the owning project journal.
An immutable replay reads the declared files from the same commit and includes their hashes in that
claim's receipt. Review how the source establishes the assumptions. The solver evaluates the SMT-LIB
model. A source fingerprint also lets a database-dependent claim identify the exact Git-pinned
Dolt checkpoint through `projects/<id>/index/dolt-head.json`.

Use SMT-LIB2 `declare-const`, `declare-fun` and `assert` forms. Write the assumptions first and the positive conclusion as the final assertion. The following is a minimal `retry-bound.smt2`.

```smt2
(declare-const retry-count Int)
(assert (>= retry-count 0))
(assert (< retry-count 3))
(assert (<= retry-count 2))
```

This model proves an integer bound under the two preceding assumptions. To connect it to a real retry mechanism, cite the source that establishes its assumptions and check that the implementation uses the modeled bounds. The verifier checks the assumptions for consistency and asks Z3 whether the conclusion can be false under them.

## Read and retain a result

| Result | How to use it |
| --- | --- |
| `proved` | Cite the claim ID, exact inputs and assumptions covered by this result. |
| `counterexample` | Review the model of a case where the assumptions hold and the conclusion fails. Correct the claim, model or implementation, then rerun. |
| `inconsistent` | Fix inconsistent assumptions before drawing a conclusion. |
| `unknown` | Inspect the reason, such as a resource limit, and retain the unresolved status. |
| `invalid` | Correct the declaration, model or source inputs and rerun. |
| `unavailable` | Check the local runtime and retry the installer if needed. |
| `disabled` | The run was explicitly switched off. |
| `no-claims` | The selected project has no declarations. |
| `mixed` | Read the separate outcomes for the selected claims. |

If formal verification is unavailable or inconclusive, document an appropriate authorized test or source review separately, with its scope and evidence. A test result can support an observation. A formal claim with a counterexample or inconsistent assumptions needs correction before reuse.

The tool prints a JSON receipt to stdout. Add `--save-receipt` to save the result under
`local/formal-verification/receipts/`, including input fingerprints and solver identity when available.
In durable knowledge or an existing decision reference, keep the model ID, the resolved commit,
the outcome and the reproducible local command. For knowledge that relies on implementation
behavior, use the existing `context.py attest` with the registry, model and each relevant
implementation file as sources after correspondence review. Refresh the proof and the attestation when
a source changes. The ordinary Git and `save.py` workflow carries the versioned knowledge, registry
and model with the owning project. Common declarations belong to the shared toolkit. Replay the
shared pilot through the local release checks.

Select claims with `--claim <id>`, repeating the option to replay a focused batch. The registry
supports up to 64 claims. An unfiltered run uses the same time budget and reports unfinished
claims as `unknown`. Replay them in smaller selected batches. A missing selected ID fails the run.
Each solver has a finite resource limit and 1.5 seconds for its two queries combined. A worker has
at most 5 seconds of wall time within a shared 20-second solver budget. Git input reads have
separate timeouts. Use the existing goal and report to record completed claims, blockers and the
next strategy. Set a task budget before assigning an independent replay.

For an independent review, give the reviewer the claim ID and exact commit. Have them compare the knowledge statement and assumptions with the source, then rerun the same check in an isolated checkout and compare the input hashes and outcome. A receipt establishes what the verifier checked in that run. Responsibility for accepting a decision remains with the existing decision workflow. [Decisions, context and knowledge freshness](../../admin/knowledge/decisions-and-context.md)
