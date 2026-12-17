# Develop and qualify AGPK locally

Use this workflow in the `architecture-graph-proof-kit` source repository. Its `main` supplies
the common ZIP. A journal pins the ZIP and versions its own data and coordinating graph.

1. Record the owner's direct assignment using [architecture task scope](architecture-task-scope.md).
   Inspect the baseline SHA and the changed capabilities, their consumers and saved evidence.
   Work on a candidate branch.
2. Agree on the observable contract before editing. Model the changed invariant and its
   assumptions, check a reachable intended case and run a negative control. Record the commands,
   inputs and results. See the [release qualification model](../../admin/knowledge/formal/unified-architecture/release-qualification.smt2)
   for the checkout, artifact identity and recovery contracts. A model result describes its
   assumptions. The implementation is checked separately.
3. Record the architecture's decisions, requirements, obligations and affected capabilities in
   its source development graph at `docs/development/graph/`. Update
   `docs/development/graph-snapshot.json` when the current shared topology changes. Rebuild the
   toolkit's graph as an enrolled product on a disposable journal from exact Git and Dolt pins.
   Check the changed typed paths and the origin of shared and project-only facts. For each
   affected journal, note the versioned interface and the acceptance check needed before
   adopting the release. Keep local run logs and machine paths outside Git.
4. Commit the candidate. From its clean checkout, run all seven local stages and optionally
   retain the accepted ZIP in a release directory. Provide the pinned local Z3 interpreter,
   TLC JAR, Lean executable binding and cached Dolt runtime. Use the Python 3.12 workstation environment.
   The full run checks the reviewed fingerprints of the required shared context maps before
   launching tests. When code changes an input to a map, review the affected rule against the
   new implementation and record that review with the shared knowledge attestation tool.

```powershell
$commit = git rev-parse HEAD
python infrastructure/admin/tools/release-verify.py --commit $commit --smt-python $z3Python --tlc-jar $tlcJar --lean-binding $leanBinding --scratch-root $scratch --release-dir $releaseDir
```

Omit `--checks` for qualification. A targeted run can succeed with status `partial`. Its
report marks what was selected, blocked or not run. The release profile runs unit tests,
legacy two-copy selftest, strict shared formal verification, Dolt integration, standalone
SMT and TLC models, and package acceptance on a clean pair of sessions. The output records each
command, exit code and log hash, plus unit-test skips and missing runtime inputs. Hyperon is
optional and reported separately. Provide `--metta-python` for changes that affect it.

Package acceptance runs the extracted archive against disposable local repositories.
Both the full profile and local upgrade check exercise routes, assignment test design,
and filesystem isolation against the candidate modules. They also check the source
audit runner and receipt integrity. The reviewed-controls receipt binds the package
pin, four suite counts and negative controls. Run the full worker-bound audit
separately as described in docs/development/atomic-audit.md. These checks do not
establish that a desktop session has switched its working directory.
It checks the AGPK package metadata, creation from an empty store, version upgrade and rollback,
exact Git/Dolt recovery, local save and proof modes. An enrolled product runs the model, source graph,
commit hook, implementation test, acceptance scenario and saved delivery verification.
Native Lean checks the Workflow 3 compositional architecture, the graph view, and the advisory
workflow contract.
A consumer sees the new provider version while retaining its current pin.
The release command copies the accepted bytes only after all required stages pass.
Inspect `local/release-verification/<run>/result.json` and the package-specific receipt.
Use a qualified package from the exact candidate that moves to `main`. Adopting it in any
journal follows [the pinned upgrade procedure](local-package.md).

Local acceptance covers the command-line workflow. A change to how a desktop client discovers
or executes hooks also needs an isolated live-client run and evidence of the actual events.

### Use the kit to develop the kit

Keep the development journal outside this repository. Install a checked core in that
journal and register the source checkout as `architecture-toolkit`. Pin its
`docs/development/graph-snapshot.json` with the product commit. Use the installed
tools to read context, trace affected requirements, replay the model with a failing
control and record the result. Give two independent critics the same base, commit
and diff digest. Record findings, the lead decision and test receipts against that
revision. Refresh the published graph after a local save. The installed checker
keeps its old pin until the replacement passes an independent rehearsal.

## Upgrade one installed local journal

For an owner-assigned local upgrade that excludes publication, use
`release-verify.py --commit <candidate> --local-upgrade-from <installed-source-sha>`
with the same pinned SMT, TLC, Lean and scratch arguments. The fixed profile exercises
the affected bootstrap and session tests, strict shared proof, the standalone SMT/TLC
models, and upgrade and rollback between these exact archive versions. Its package
check includes native Dolt, Lean and the enrolled product cycle. It requires every
selected test to pass, preserves both archives and records their digests.
The report field `localUpgradeVerified` applies to this version pair. The common
release and its transport tests retain their separate qualification.

Before local activation, verify the intended project's real Git/Dolt pair on a copy,
its extension pin and pending edits, and the client operations affected by the upgrade.
Use the verified archive bytes for that project. Keep the prior package for rollback.

## Check what a unittest detects

Count executed tests separately from evidence about individual assertions.
During package acceptance the installed tool reads the versioned
`infrastructure/admin/knowledge/assertion-cases.json` and its product graph.
Review each fault against the linked requirement and feature. A product can use
its own reviewed plan and import paths. Run only trusted local source and tests.
The fresh snapshots protect the checkout from ordinary edits and do not sandbox
arbitrary Python code. No test runs on a schedule.

```text
python infrastructure/deploy/tools/unittest_evidence.py --repo CHECKOUT --commit SHA --plan infrastructure/admin/knowledge/assertion-cases.json --output FRESH_DIRECTORY --lean-binding LOCAL_LEAN_JSON
```

Each case names one unittest method and a unique assertion in Python AST
spelling, plus exact, unique single-line replacements in a separate source file.
The same test runs against the committed code and a modified private snapshot.
The probe observes execution of the first guard in the baseline and every edited
line in the control. It checks the failure location and the unittest framework
frame. A literal assertRaisesRegex also runs without its message predicate on
both versions. Other assertion types reuse the same pair. The observation only
covers calls traced in the test thread. A crash, skip, setup error, unrelated
failure or unobserved line makes the result inconclusive.

| Finding | Interpretation |
| --- | --- |
| detected | The designated assertion failed with and without the supported message check. |
| diagnostic | Only the literal regular expression distinguished the mutation. |
| survived | The mutation passed both observations. A second guard may preserve behavior. |
| inconclusive | The measurements do not justify any of those findings. |

Read report.json and the named case directories. Compare their hashes with
the package receipt. The Lean model proves a rule over observations, checks
the Python table on all 81 input combinations and rejects a diagnostic counted
as detection. It assumes accurate observation. Without a binding the standalone
report explicitly says not-run. Reviewers still need to inspect the requirement,
control, source and expected observation, including assertions that directly
compare strings. Coverage outside the listed controls is unknown. Summaries
count experiments per requirement. They never establish approval or completion.

## Release lanes

Start dev/<feature> at develop. Optional dev-parts/<feature>/<part> branches
start from the feature and merge back into it. Git cannot store a ref and
a descendant of the same ref together. Remove merged parts after readback.
Fast-forward review to a completed feature when possible. Serialize acceptance.
Qualify that exact review SHA locally, including upgrade and rollback. If either
input moves, reconcile on the feature and qualify the resulting candidate again.
Promote only the accepted SHA to develop. Prepare the graph links to the candidate
and intended release tag before promotion. Fast-forward main and reconcile review
to that same SHA, then publish the matching tag and verified archive. Read back
the immutable release ID, tag target and asset digest into the project journal.
Delete the feature only after verifying ancestry, remote refs and journal delivery.
Use ordinary fast-forwards and conditional deletion of the exact merged ref.
If publication fails, resume the same release from the durable outbox.
