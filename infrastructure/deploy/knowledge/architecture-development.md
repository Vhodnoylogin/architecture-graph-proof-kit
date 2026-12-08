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
   its source development graph at `docs/development/graph/`. For each affected journal, note the
   versioned interface and the acceptance check needed before adopting the release. Keep local
   run logs and machine paths outside Git.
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
It checks the AGPK package metadata, creation from an empty store, version upgrade and rollback,
exact Git/Dolt recovery, local save and proof modes. An enrolled product runs the model, source graph,
commit hook, implementation test, acceptance scenario and saved delivery verification.
The Workflow 3 release fixture also checks its compositional architecture with native Lean.
A consumer sees the new provider version while retaining its current pin.
The release command copies the accepted bytes only after all required stages pass.
Inspect `local/release-verification/<run>/result.json` and the package-specific receipt.
Use a qualified package from the exact candidate that moves to `main`. Adopting it in any
journal follows [the pinned upgrade procedure](local-package.md).

Local acceptance covers the command-line workflow. A change to how a desktop client discovers
or executes hooks also needs an isolated live-client run and evidence of the actual events.
