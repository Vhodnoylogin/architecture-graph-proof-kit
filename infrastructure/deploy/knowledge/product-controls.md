# Product development controls

Tags: architecture, formal verification, dependency graph

An enrolled product requires a design check before the implementation commit and a graph
registration before Git pushes the implementation. Apply this to new functionality, changes
to observable behavior, interfaces, dependency pins and the internal decisions that can affect
their guarantees. A research task may record a proposed decision and its evidence without
issuing a plan. Retain failed checks and revise their inputs before continuing.

## Start and prove the design

1. Use the journal from the active `projects/<id>` branch. Run `product-development.py start
   <product> "<task>" --product-checkout <path>`. Resolve the product's requirements, current
   checkout, dependency versions, incoming changes and open issues. Open the relevant tool and
   test cards. Use a clean Git worktree at the exact base for the implementation.
2. Record the design decisions and rationale through `ledger.py decide`. Follow the decision
   workflow for acceptance and save the accepted decisions, authoritative requirement entries,
   their approved observable contracts and the linked graph. Keep assumptions, the approved SMT
   goal and an admission witness in the contract. The witness describes a reachable meaningful
   case in the approved domain. Review these independently of the candidate design.
3. Create `knowledge/product-plans/<id>.json` in the owning journal. Provide `version: 1`, `id`,
   `product`, a one-line `summary`, owned `features`, accepted `decisions` (numeric ledger IDs),
   approved `requirements` (manifest entry IDs), `impact` and `models`. Under `impact`, use
   `nodes` (the planned `{id, kind}` entries), `edges` and `removeEdges` (the normal graph edge
   objects). Declare expected additions and removals, including versioned capabilities and
   links that cross a product boundary. Use empty arrays when there is no edit of that type.
   A new feature can be declared in the graph with its approved requirement before implementation.
4. For each model give the manifest `obligation`, the project-relative `contract` path, separate
   `candidate` and `negative` files containing one SMT Boolean term each, and a list of optional
   `evidence` paths. Use pending decisions, failed model results and proposed revisions as
   input to the next design iteration. Keep an approved requirement and its implementation
   model distinct. Record which runtime and integration assertions remain to be tested.
5. Run `product-development.py plan <plan.json> --product-checkout <path>` from the journal's
   Git checkout. It verifies the clean source base, the decision history, the connected Git/Dolt
   scope and the approved SMT contract. The solver must find a feasible witness, prove that the
   candidate covers the approved goal and find a violation for the deliberately weaker model.
   Retain the result and read the reported affected features, consumers and obligations. A change
   to a relevant graph link, contract, accepted decision or source base requires a fresh plan.

The proof is about the model under its declared assumptions. Establish correspondence with the
implementation using the relevant checks on the exact source, build or runtime. For each affected
claim retain the method, exact inputs, acceptance threshold, outcome and evidence digest. Execute
project tools when their check is applicable and authorized. A failed, disabled or unavailable
formal pre-check blocks issuance. Previous graph records and saved evidence remain readable in
`off` mode.

## Bind the code and save the graph

An enrolled checkout must use its exact bound journal for `start` and `plan`. The tools report the
selected and bound journal paths before issuing a context marker or running the solver. For an
independent rehearsal clone, install product controls against its own local project journal. Use a
separate clone when the existing product worktrees share the same Git hooks and binding.


The installed Git commit hook checks the already verified plan and its pinned inputs in the same
product worktree and records the exact staged tree. Use one implementation commit per
plan. Run the implementation checks and create the normal change record in
`knowledge/product-changes/<id>.json`. Use `version: 2` and include the `plan` reference returned
by the plan command (`path`, `sha256`, `receipt`, `receiptSha256`). In each performed check add
`evidenceSha256` mapping every `evidence` path to the SHA-256 of its exact bytes. Required check
methods need outcome `passed`. Preserve other results at their actual statuses.

Run `product-development.py finish <record.json> --product-checkout <path>`, then save the journal
through `save.py`. `finish` checks the actual commit and parent, the staged implementation seal,
the replayed proof and the declared graph edit. The resulting change node refers to the decision,
proof and implementation evidence through its versioned record. Preserve old consumer pins until
their checks establish that the replacement is suitable. Resolve each affected consumer in its
product work when that task is authorized.

The push hook checks new source commits against the committed journal records and their exact Dolt
graph. It reads each plan and its evidence from the Git snapshot that first recorded the change, so
later requirements and checks remain independently versioned. A working graph edit alone is
insufficient. This also applies to a new branch tip.

## Workflow 2: product graph and acceptance

For a product enrolled with `"workflow": 2`, use a version 2 plan. Plan `productAcceptance`
before editing. Use `{"status":"required","scenario":"<stable scenario>","criteria":["<observable result>"]}`
when a product-level check is applicable and needed. Otherwise use
`{"status":"not-applicable","reason":"<specific reason>"}`. Keep the formal model, implementation
test and product acceptance separate. Select the test and product procedures that cover the approved
requirements. A product scenario can be an offline check through its real interface, a manual
check or an authorized runtime check, depending on the requirement.

After the solver passes, implement and stage the source change. Generate and review the graph
fragment, then stage it and commit it with those same changes:

```text
python infrastructure/deploy/tools/product-development.py graph --product-checkout <path>
```

The fragment is appended to `docs/development/graph/<plan-id>.json` in **the product repository**.
It links product features, owned graph changes, requirement and obligation IDs, the baseline,
the proof fingerprints and the changed files. Review the staged fragment before committing a
public product. Private plan and evidence contents stay in the owning journal. Regenerate the
fragment if the set of staged source paths changes. The commit hook checks the exact Git tree
and preserves earlier fragments. The graph grows with new changes. Past decisions and releases
retain their original references in the journal.

Run implementation tests against an isolated tree materialized from the exact clean product commit.
Use an executable and separate arguments after `--`, with relative paths to product sources:

```text
python infrastructure/deploy/tools/product-development.py test --product <id> --product-checkout <path> --evidence knowledge/product-evidence/<run>.json -- python -m pytest
```

The runner reads Git blobs directly. It excludes checkout filters, ignored files and checkout-local
dependencies. Pin any other procedure inputs separately. Git LFS objects, submodules and
symlink-dependent tests need a separately qualified snapshot procedure. Select the real command
for the product. Require passing tests for the exact revision before
finalizing. Preserve failed runs in the evidence and task report.
Keep credentials out of command arguments and saved evidence.
Use the returned `execution` and `evidenceSha256` in each test check of the version 3 change
record. List its runner receipt in `evidence`. The runner writes the command, exit code, source
SHA and hashes of raw logs. Raw logs stay under `local/product-test-logs/`. The agent reviews
the logs and confirms that the executed command covers the intended behavior.

Run authorized product acceptance through the managed runner after those tests. Pass one
`--after-test` for each passing implementation receipt in the change record:

```text
python infrastructure/deploy/tools/product-development.py acceptance --product <id> --product-checkout <path> --after-test knowledge/product-evidence/<run>.json --evidence knowledge/product-evidence/<acceptance>.json -- python acceptance_scenario.py
```

The acceptance command enforces its scenario's criteria in its exit code. Keep its authorization,
declared environment and separate evidence of what it exercised. `finish` and save check ordering
against the local runner records. Authorized manual observations can accompany the managed run.
Use `blocked` if the required scenario cannot be executed through an authorized local procedure.
The version 3 change has a top-level `productAcceptance`:

- A performed check uses `status` (`passed` or `failed`), `reason`, exact source `commit`,
  the planned `scenario` and `criteria`, `artifactSha256`, `environment` (a map of names to
  versions or settings), `authority` (the reference that authorizes the action), `executionReceipt`
  and `evidence` (a map from journal evidence paths, including that receipt, to SHA-256).
- Copy a planned `not-applicable` disposition as written. A `blocked` check also records the
  `authority` and hashed `evidence` for the specific applicable restriction, such as a
  prohibition on game launches or a requirement for missing launch authorization. Keep the
  product qualification open.
- Preserve failed and pending checks in the journal's evidence and report. Resolve these before
  finalizing. A blocked or inapplicable check keeps its status if the source change is delivered.

`finish`, project save and product delivery validate the declared evidence. The resulting exact
source SHA, cross-product dependencies, provider versions, consumer impact and acceptance
evidence stay in the shared project graph and its Git/Dolt snapshot in **ai-project-meta**.
On another product, sync the journal and run `start` to surface changes in that product's
dependencies. An updated provider surfaces for review and retains old consumer pins until a
targeted consumer check passes. A graph link can require later work in a separate product.

## Save a reviewed task scope

For a package-backed direct Dolt journal, pass `save.py --local-only --scope=<manifest.json>` with
an absolute manifest path outside the journal and a message. Use one writer for the selected files.
Keep the reviewed Git head and list each selected journal file by its exact repository-relative path.
The save keeps other staged, unstaged and untracked files outside the commit. It saves the journal's
Dolt pointer when needed. Write the report and its evidence before reviewing the scope.

```json
{
  "version": 1,
  "gitHead": "0000000000000000000000000000000000000000",
  "paths": ["projects/demo/knowledge/product-evidence/result.json"],
  "dolt": {"base": "00000000000000000000000000000000", "working": "11111111111111111111111111111111"}
}
```

Replace the example hashes with the actual revisions. For a clean Dolt store aligned with the Git
pin, omit `dolt`. For graph or ledger edits, review the complete Dolt diff, take `base` from the Git
pin and take `working` from `SELECT DOLT_HASHOF_DB()` in the local native repository. A shared
Dolt working root still requires writer coordination for that save. The command rejects a changed
checkpoint and refuses a selected file that already has staged changes. If a Git check rejects
after the reviewed Dolt checkpoint was created, correct the check and retry against the same
manifest while both the Git head and reviewed Dolt root still match.

## Activate and check coverage

Workflow 3 design uses an owner-approved baseline. The operator enrolls the owner's SSH public
key through a trusted local channel as `project-owner ssh-ed25519 <public-key>` in
`local/product-authority/<project-id>.allowed-signers` beside the journal checkout. The owner
reviews `knowledge/owner-baseline.json` (`version: 1`, `project`, `files` mapping knowledge paths
to SHA-256, and `replaces` with the previous manifest SHA-256 or `null` for the first approval).
Include `knowledge/requirements.json`, selected requirement documents and sources in
project knowledge, observable contracts, and the Lean model defining the admissible input domain.
Sign with `ssh-keygen -Y sign -f <owner-key> -n agpk-owner-baseline-v1 <owner-baseline.json>`.
Save the manifest and `.sig` with those files. A changed baseline needs a new owner signature.
Keep the private key with the owner and restrict local signer enrollment separately from agent
write permissions where independent approval is required. Review how the approved text maps to
the model and scenarios separately. Older saved results retain their original evidence format.

In `knowledge/product-controls.json`, use `{"version":1,"products":{"example":{"requiredChecks":["test"]}}}`
with each enrolled graph product and its required implementation methods (`test`, `review` or
`measurement`). Commit enrollment to the owning journal after verifying its repositories. The
project rollout owns this file. Ordinary saves preserve existing enrollment.
Add `"workflow": 2` alongside `"requiredChecks": ["test"]` to require the four-stage workflow
and the source graph on future changes. Saved records retain the rules at their original
registration. Activating the workflow does not require rewriting their Git history.

From the journal checkout, run `python infrastructure/deploy/tools/product-gate.py install <product>
--product-checkout <path> --check` to check eligibility, then use the same command without `--check`.
Use `product-gate.py audit --product-checkout <path>` to validate the installed path. The installer
requires compatible Git hook settings and leaves other hooks intact. The hooks apply to worktrees
using that Git repository's hook directory. Repeat installation on independent clones and machines.

The worktree checks govern ordinary Git commands where they are installed. File edits are still
possible before a commit. A separately administered required control on the target Git server is
needed to enforce the same policy on every pushed branch or merge. Its worker needs read access to
the approved journal snapshot and the matching Dolt revision, and must verify the exact candidate
SHA using a trusted checkout of the verifier. A protected branch with a rule name alone establishes
no such verification. Keep published check access and write privileges separate.


## Workflow 4: prove what each test checks

Enroll a compatible product with `"workflow": 4` and `"requiredChecks": ["test"]` before starting.
Version 4 adds a `tests` array to the Workflow 3 plan. Each entry names the test's Python
file and callable, one function from the approved architecture, an associated requirement or
module contract, the requirement obligation, and concrete compliant and violating observations.

```json
{
  "id": "test-increment",
  "locator": {"path": "test_counter.py", "symbol": "test_increment"},
  "functions": ["increment-function"],
  "target": "increment-req",
  "obligation": "increment-obligation",
  "efficacy": {"cases": [{"args": [0], "expected": 1, "violating": 0}]}
}
```

Use one test file per test and at least one test per obligation in the plan. Under the initial
Python integer profile, import the declared function directly, call it with the declared arguments
and assert the exact integer type and value. The test can contain multiple cases. The source graph
binds the test's exact blob, function blob, assertions and controlled defects to the commit. It
rejects changed test files without a declaration.

Before code changes, `plan` checks in Lean that each declared input is admissible and that the
compliant observation satisfies the modeled contract. The exact oracle accepts that observation
and rejects the declared violation. Retain the checked model, which defines the domain and
assumptions. The workflow qualifies the listed observations and faults. The resulting finite
evidence does not establish equivalent behavior for all executable inputs.

Pass the exact plan reference to the local developer and critic workflow. Apply the reviewed
replacement bytes, generate the source graph and commit the exact candidate. Run each graph
test with the managed runner:

```text
python infrastructure/deploy/tools/product-development.py test --product <id> --product-checkout <path> --verified-plan <plan-id> --test-id <test-id> --evidence knowledge/product-evidence/<run>.json
```

The runner executes the committed test and each controlled defect on fresh local snapshots.
Success requires the original test to complete and each control to reach the exact assertion.
A process that exits early or fails at a different point cannot qualify the assertion. The run
retains original and control log hashes and the binding to the proved model as separate evidence.
Then run the applicable product acceptance scenario with `--after-test` for each passing test.

Pass the exact candidate and test receipts to a separate primary-model agent through
[the independent review procedure](local-agents.md). Add the resulting `agentReview` reference
to the version 4 change record. Finish, save and delivery verify the plan, exact test receipts and
two reviews. The product graph versions test topology with the code. The saved journal change
links the product revision and impact graph to the proofs, review and execution evidence.
Earlier workflows and records retain their original formats.
