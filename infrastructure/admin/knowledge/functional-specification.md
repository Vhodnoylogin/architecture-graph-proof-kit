# Functional specification and verification obligations

Tags: архитектура, знание, правила

Owner-approved functionality specifies the desired system. Treat it as the starting point for
reasoning about that system. Conformance is a separate obligation about an implementation.
An assumption describes the environment or the scope of a model and needs its own justification.

## Work from an approved baseline

1. Write observable requirements in the owning journal's `knowledge/` with stable IDs,
   acceptance conditions and references to owner instructions or accepted decisions. Record
   definitions, environment assumptions and unresolved questions separately. Check for
   overlapping rules, conflicts, gaps, feasibility and valid boundary cases before implementing.
   Obtain an owner decision when behavior must change. Link the replacement to the previous
   decision and retain both versions in the [decision history](decisions-and-context.md).
2. Trace derived requirements, invariants and component contracts to their premises. Give each
   substantial feature, defect fix, refactor or optimization a traceable objective and observable
   obligations. A source path identifies where the contract is enforced. An obligation states
   what to check, which behavior and boundaries it covers and what evidence is required for acceptance.
   Start with the touched scope in existing projects. A short change can use the relevant report
   and tests. Use the structured manifest below for durable obligations that need to be checked again.
3. Choose the evidence for each obligation before implementation. Use tests for actual behavior,
   review for correspondence and assumptions, measurements for performance, and formal analysis
   for selected well-defined rules or invariants. Keep the verified behavior under refactoring.
   Measure the same workload before and after an optimization using the same correctness checks.
4. Compare the result with the baseline and review the required evidence. For a consequential
   change, have a reviewer independently compare the requirements, inputs and code and reproduce
   the decisive check from pinned inputs. Record the outcome, remaining gaps and next decision in the
   existing goal or task. Count obligations accepted against their criteria. Set time or attempt
   limits for open work and change approach or escalate when repeated runs yield the same blocker.

Keep the specification, graph, selected models and evidence summaries in the existing Git journal.
Keep authorization, progress and references to evidence in its existing decisions, tasks and
journal tables, carried by the project's configured backend. In Dolt projects, retain the
specific checked data revision when a claim is about rows. Save new evidence against that
revision in a later checkpoint. Use the [existing save workflow](../../deploy/knowledge/project-deployment.md).

## Give the verification a meaningful scope

Write down the inputs, assumptions, property and the link to code or data before choosing a tool.
For a formal check, show that the assumptions are jointly satisfiable and that relevant
preconditions can occur. Exercise representative and boundary cases. Where feasible, introduce a
controlled violation and require a counterexample or test failure. Affirming the conclusion as a
premise, excluding the critical cases or weakening the approved property invalidates the result.

Z3 establishes the declared consequence under the modeled assumptions. A satisfiable model can
still be incomplete or describe unreachable behavior. Lean proofs inherit their assumptions and
formal definitions. A bounded model check covers its stated bounds. Runtime integration, human
preferences and external systems usually need complementary tests, measurements or observations.
Use the smallest check that resolves the risk. [Formal verification runbook](../../deploy/knowledge/formal-verification.md)

Keep hypothesis and outcome separate. Record the evidence method, result, reviewed scope,
reviewer and exact source revisions. A passing test, a bounded model check and a proof of a
formal statement remain different results. A proof of a model requires separate correspondence
evidence when used to support implementation conformance. In `off` or `unavailable` mode, run
the structural checks and ordinary verification. Preserve existing evidence with its original
inputs and leave any unfulfilled formal obligation open.

## Declare and check a trace

Add `projects/<id>/knowledge/requirements.json` in the owning branch when maintaining a set of
durable obligations. `document` is relative to the owning journal. Put the ID in the named
knowledge document to identify its section. `dependsOn` lists the IDs of premises. Each
obligation traces to a requirement and each evidence entry links to one obligation. Give
each evidence entry its own Markdown document. Optional `sources` are checkout-relative
paths in the shared toolkit or owning journal. Use them for code, tests, model files and
verifier dependency locks where they belong in the trace.

```json
{
  "version": 1,
  "entries": [
    {"id": "bounded-retry", "kind": "requirement", "document": "knowledge/retries.md"},
    {"id": "attempt", "kind": "definition", "document": "knowledge/retries.md"},
    {"id": "retry-contract", "kind": "contract", "document": "knowledge/retries.md",
     "dependsOn": ["bounded-retry", "attempt"], "sources": ["projects/example/tools/retry.py"]},
    {"id": "no-fourth-attempt", "kind": "obligation", "document": "knowledge/retries.md",
     "dependsOn": ["retry-contract"]},
    {"id": "retry-failure-test", "kind": "evidence", "method": "test",
     "document": "knowledge/retry-test.md", "dependsOn": ["no-fourth-attempt"]}
  ]
}
```

The other specification kinds are `assumption`, `derived-requirement` and `invariant`.
Evidence methods are `formal-proof`, `model-check`, `test`, `review`, `measurement` and
`observation`. For example, define an attempt as one transport invocation including the
initial call, and require at most three per request. Force consecutive failures and assert
that the implementation makes exactly three invocations. A fourth invocation should fail
the test. Successful delivery depends on a separate environmental assumption and obligation.

Run from the configured project's checkout before accepting or reusing an obligation's evidence.

```text
python infrastructure/admin/tools/context.py obligations --id no-fourth-attempt
python infrastructure/admin/tools/context.py attest projects/example/knowledge/retry-test.md --source projects/example/knowledge/requirements.json --source projects/example/knowledge/retries.md --source projects/example/tools/retry.py --actor reviewer --evidence "<test command, result and checked commit>"
python infrastructure/admin/tools/context.py obligations --id no-fourth-attempt
```

Omit `--id` to list all obligations. Follow `requiredSources` and use one `--source` for
each path when attesting after verification. The report rejects invalid IDs, missing edges,
cycles and out-of-scope paths. It checks evidence and transitive source fingerprints on each read
and reports undeclared attestation coverage in `unrecordedSources`. Changes to a dependency
invalidate the applicability of the affected evidence as `needs_review`. A manifest edit causes
all attested evidence in that manifest to be reviewed. Keep the previous results in Git and the
journal. Projects without the manifest report `not_configured` and continue using existing tools.

`inputs.status=current` means the declared bytes match their attestation. Read the evidence
document for the outcome and verify that all evidence required by the obligation is present and
adequate. The report can succeed with pending evidence. It does not establish owner authorization,
discover undeclared files or certify a proof. The active decision and any conflicts still need
review before using the baseline. For product code in another Git repository, store its checked
commit and relevant paths in a versioned pin referenced by the trace. Independently compare it
with the product revision being accepted. Updating the pin invalidates the old attestation.
The report does not inspect external checkouts, installed tool binaries or live services.

## Evaluate the workflow

Pilot it on a few comparable tasks with unchanged acceptance criteria, including a behavior
change, a refactor and a small invariant. Compare with the previous procedure at the same starting
revision in independent worktrees. Keep model and effort comparable. Ask an independent reviewer
to score fulfilled obligations and detect deliberately introduced violations using pinned checks.
Record regressions, stale evidence detected, rework, elapsed time and total measured model usage
including review and retries. Keep correctness fixed when comparing cost and report missing
measurements. [Measurement and comparison tooling](capabilities.md)
