# Product development controls

Tags: architecture, formal verification, dependency graph

Ordinary local Git checkpoints remain available throughout development.
For a verified delivery, check the design and proposed tree, then register the tested
implementation in the graph before pushing through the enrolled product workflow. Apply this to new functionality, changes
to observable behavior, interfaces, dependency pins and the internal decisions that can affect
their guarantees. A research task may record a proposed decision and its evidence without
issuing a plan. Retain failed checks and revise their inputs before continuing.

## Products with a local Git identity

Assign a stable `agpk-local:<32 lowercase hex digits>` repository ID to the product node.
Create a bare copy from the existing, approved Git history on the local machine and configure
the checkout's `origin` to its full local path or hostless `file://` URL. Keep the identity
when restoring the same product on another machine.

In the session directory, the owner sets `local/product-identities/<32 hex digits>.json`:

```json
{
  "version": 1,
  "origin": "/absolute/path/to/product.git",
  "anchor": "0123456789abcdef0123456789abcdef01234567"
}
```

Use the canonical bare repository path and an exact approved commit that exists in the bare
origin and precedes or equals the checkout's HEAD. The mapping is machine-local. The graph
and capability receipts carry the portable ID. The gate checks configured and effective fetch
and push URLs, then observes Git objects without transport. Each pushed branch or tag must
resolve to the anchor or a descendant, even when it points to a commit other than HEAD.

For an authorized push from the enrolled checkout, keep that local `origin`. You may select
it, name an additional Git remote or specify a network URL directly. A second local path
needs a named remote. Give that remote one URL. Its optional `pushurl`, effective fetch and
push URLs and the destination passed to the hook must all match it exactly. Check for URL
rewrites if they differ. No separate AGPK approval is needed. Keep the isolated session
copy on its single origin. Products enrolled by network identity still require a matching
destination. Synchronize the journal separately.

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


Use ordinary `git commit` to save local work at any point. For AGPK to check an implementation,
run `product-gate.py check-staged --product-checkout <path>` after staging the source and its graph,
then commit that tree, or use the typed AGPK `commit` operation to do both. The explicit check
validates the plan and its inputs and records the exact staged tree. Use one implementation
commit per plan. Keep intermediate checkpoints in a separate ordinary Git checkout or branch
when the implementation must retain its original baseline. An AGPK-isolated checkout expects its
existing single branch. Run the implementation checks and create the normal change record in
`knowledge/product-changes/<id>.json`. Use `version: 2` and include the `plan` reference returned
by the plan command (`path`, `sha256`, `receipt`, `receiptSha256`). In each performed check add
`evidenceSha256` mapping every `evidence` path to the SHA-256 of its exact bytes. Required check
methods need outcome `passed`. Preserve other results at their actual statuses.

Run `product-development.py finish <record.json> --product-checkout <path>`, then save the journal
through `save.py`. `finish` checks the actual commit and parent, the explicitly checked tree,
the replayed proof and the declared graph edit. The resulting change node refers to the decision,
proof and implementation evidence through its versioned record. Preserve old consumer pins until
their checks establish that the replacement is suitable. Resolve each affected consumer in its
product work when that task is authorized.

### Development branches and delivery evidence

The product `pre-push` hook checks each destination separately. Every tag and the
branches `main` and `master` (including case variants) receive an advisory evidence check.
All other branches, including `develop`, accept work in progress by default. An authorized
push to a development branch can share several commits and a graph snapshot while
verification is pending. It creates no release claim or delivery receipt. Keep these
destinations free of deployment triggers. The hook rejects draft tips containing files
under `.github/workflows/`. Origin checks, preserved hooks, Git LFS and server permissions
still apply. AGPK grants no network authority.

To narrow the set of development branches, add `"developmentBranches": ["develop", "draft/integration"]`
to the product in `knowledge/product-controls.json`. Use a nonempty list of distinct exact
short names. The names `main`, `master` and `HEAD` are reserved. With this list, all unlisted
branches receive the same advisory check. Save the journal, reinstall the product gate on each
enrolled checkout and check the installed list with `audit`. Remove the field, save and
reinstall to restore the default. The list leaves plan selectors and tested tree seals
unchanged. Changes to verification policy or proof inputs still require verification.

A product release delivers tested code to main. A release page and an archive
are optional. The lead checks the intended revision and resolves findings before
calling it tested. Missing evidence or an unavailable journal produces a warning
and a pending observation per tip. It does not veto Git delivery. A successful
push alone never proves verification. Use verify for a strict evidence verdict.
For a push with several destinations, review each tip independently. The hook
checks the final commit of each such branch or tag against the saved journal Git and
Dolt pair. Intermediate drafts need no separate records. An exact change record for
the tip takes precedence. If none exists, the gate can verify a separate graph snapshot
using all of the following evidence.

- In the saved `projects/<id>/index/graph-sources.json`, the product pin has `mode`
  set to `snapshot`, `commit` equal to the tip and `implementationCommit` equal to its
  sole, direct parent.
- The tip changes only `docs/development/graph-snapshot.json`, a regular `100644` file.
  The snapshot and linked sources pass the same checks as a graph rebuild. Provide
  `local/graph-bindings/<id>.json` for the other products in the manifest.
- The exact parent has a saved change record that passes all required checks. The
  test evidence belongs to that implementation. The graph snapshot records no new test.

Run `product-gate.py verify <tip-sha> --product <id> --product-checkout <path>` for an
independent check of a full commit SHA. Add `--base <ancestor-sha>` to audit all commits
in `base..tip` as well. Use the full ancestor SHA. The result maps each checked commit
to its verified source in `implementations`.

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
fragment if the set of staged source paths changes. The explicit check validates the exact Git tree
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
  missing test environment or an explicit restriction on external access. Keep the
  product qualification open.
- Preserve failed and pending checks in the journal's evidence and report. Resolve these before
  finalizing. A blocked product check also prevents verified delivery. Retain any planned
  `not-applicable` disposition and its reason.

`finish`, project save and product delivery validate the declared evidence. The resulting exact
source SHA, cross-product dependencies, provider versions, consumer impact and acceptance
evidence stay in the shared project graph and its Git/Dolt snapshot.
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

Workflow 3–4 uses an owner-approved journal Git commit by default. Save proposed requirements
in the journal and have the owner review the exact commit. In the session root beside the
journal checkout, put `{"version":1,"commit":"<full journal commit SHA>"}` in
`local/product-authority/<project-id>.json`. Enrol the reviewed SHA on each workstation.
Use a commit in the journal's history. A ref, abbreviated SHA, missing approval or implicit
selection of HEAD cannot authorize a plan. Keep approval updates under the owner's control.
When the requirements change, save the proposal, review its commit and replace the local pin
explicitly. An unrelated later journal commit can use the same approved baseline.

`plan` checks the complete `knowledge/requirements.json` and the selected obligations' transitive
requirement documents and sources, observable contracts, and Lean model. Their bytes must match
the approved Git snapshot, current journal and working files. Staged changes to these inputs
also block planning. The proof receipt records `inputs.requirementsCommit`. An in-progress
plan must still match the local approval. Published or archived receipts retain their
original approval and can be checked without the current workstation pin.

Projects that require proof of the approver's identity can opt into SSH verification with
`{"version":1,"mode":"signed"}` in the same local file. An existing
`local/product-authority/<project-id>.allowed-signers` enrollment continues to select signed
mode when the JSON file is absent. Enroll `project-owner ssh-ed25519 <public-key>` there through a
trusted channel. In the journal, review `knowledge/owner-baseline.json` (`version: 1`, `project`,
`files` mapping approved knowledge paths to SHA-256, and `replaces` with the previous manifest
SHA-256 or `null` for the first approval). Include the manifest of requirements, the selected
requirement documents and sources in project knowledge, the observable contracts and the Lean
model. Sign with
`ssh-keygen -Y sign -f <owner-key> -n agpk-owner-baseline-v1 <owner-baseline.json>`
and save it with the `.sig` and the approved inputs. The key stays with the signer. Restrict
local approval files and signer enrollment with OS permissions if agent processes require
independent authority. Review separately how the approved text maps to the model and tests.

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
Run `product-gate.py migrate-local-hooks --product-checkout <path>` to update legacy local hook
wrappers after upgrading the bound journal. The migration preserves the native push hook and
existing repository guards.

For a checkout with reviewed existing Git guards, pass `--preserve-hooks <manifest.json>` to the
eligibility check and the install. The manifest contains `"version": 1` and a `"hooks"` object
mapping each selected `pre-commit`, `pre-push`, or `reference-transaction` hook to the SHA-256
of its exact executable bytes. AGPK retains the commit and push guards as verified companions
and leaves the reference-transaction guard in place. The existing local commit guard keeps its
own exit status. A chained push guard receives the original remote arguments and input, and
publication requires both it and the applicable AGPK destination checks to pass.
Keep the separate built-in Git LFS preservation path for the standard LFS hook.

The worktree's native hooks apply wherever its Git hook directory is used. A separately
administered required control on the target Git server is
needed to enforce the same policy on every pushed branch or merge. Its worker needs read access to
the approved journal snapshot and the matching Dolt revision, and must verify the exact candidate
SHA using a trusted checkout of the verifier. A protected branch with a rule name alone establishes
no such verification. Keep published check access and write privileges separate.


## Workflow 4: prove what each test checks

Enroll a compatible product with `"workflow": 4` and `"requiredChecks": ["test"]` before starting.
Version 4 adds a `tests` array to the Workflow 3 plan. Each entry names the test's source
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

Specify `efficacy.profile` to use one of the following bounded profiles. Omitting it retains
`python-integer-oracle-v1` and the original receipt format.

- `python-structured-oracle-v1` calls the exact top-level Python function and recursively
  compares typed JSON values. A Boolean and an integer are distinct observations. Add
  `efficacy.projection.inputs` in the model's input-parameter order. Each entry has `path`
  (starting with a zero-based argument index, followed by object keys or array indices)
  and `op` (`value`, `length`, or `presence`). `value` maps integers and Booleans to integers
  (`false` to 0 and `true` to 1). `length` counts array or object entries. `presence` returns
  0 or 1. Use `ifMissing` only with `value` or `length` to model a missing path explicitly.
  `efficacy.projection.outputs` lists precise JSON values whose zero-based positions are the
  modeled output codes. Save the same projection in the owner-pinned architecture model at
  `testProjections.<test-id>` and review its interpretation against the requirement. `plan`
  rejects changed projections before running Lean. Lean checks the projected domain, cases and
  exact typed observation equality. The runtime independently checks all JSON fields.
- `cpp-integer-oracle-v1` compiles the exact C++17 harness and the complete named translation
  units with the pinned local `clang++`. Add `efficacy.native` with the tracked `header`,
  `sources`, and ordered `parameters` (`int`, `float`, or `double`). The target is one
  unoverloaded `extern "C" int` function. Inputs are mathematical integers represented
  exactly by their native parameter types. The test file exposes `main`. Commit the exact
  harness generated by `product_test_efficacy._template(spec, function_locator)`. It checks
  the result type and every declared value. The binding includes the transitive tracked quoted
  includes and the test records the compiler digest. The source graph identifies named
  C++ free functions. A changed bodyless header named by the test can contain an optional
  `#pragma once`, comments and the exact C ABI prototypes for the tested symbols, with
  the plan's ordered scalar types. An existing header may start with a subset of those
  prototypes. Its staged version must contain every planned prototype. Its implementation
  may directly include that header.
  The check reads the staged Git tree and matches the full include closure to the test
  binding. Other changed declarations and directives retain their source coverage checks.
  Unsupported C++ syntax may need
  a more specific source reader before it can enter this workflow.

For C++ testing, create `local/product-oracle-tools.json` beside the local Lean binding.
Supply `{"version":1,"clangCpp":{"path":"<absolute clang++ path>","sha256":"<sha256>"}}`
and provision the workstation's C++17 headers and linker. The runner disables user compiler
configuration files and supplies its own fixed compile options. Compile failures and early
termination are rejected by the same efficacy gate as unsuccessful assertions.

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

The runner executes the committed test and each controlled defect in a fresh temporary directory
outside the product checkout. It removes the temporary tree after the run and retains the raw logs
beside the journal. On Windows the runner uses the shorter usable host temporary path to leave
more room for tracked names and opens the exact source files with the Windows long-path syntax.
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

## Test design in the main workflow

During requirement analysis, derive typical inputs and boundaries. Include tests
in the main assignment. Each test must be atomic and cover one observable property.
Define its expected result and counterexample before code. Delegate to a fresh
writer and have the critic check independence and diagnostic precision.
Return evidence to the same assignment. See the workspace guide in
infrastructure/deploy/knowledge/workspace.md for the tests field.
