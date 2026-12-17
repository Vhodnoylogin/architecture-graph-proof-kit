# Workflow entry for managed projects

## Why

In 6434884 and 4ac99eb a graph prompt supplied information and an active task suppressed
the missing-start advisory. A workspace assignment recorded work without exercising the
product plan checker. Private agents and explicit checks used separate routes. Native Git
checkpoints deliberately preserved work. None of these facts demonstrated a checked design.
A missing requirement calls for research and formalization. Never infer approval from a draft.

## Update and recover

1. Use [package upgrade](workspace.md) on an independent copy with the previous Git/Dolt
   revisions, drafts, index and recovery receipts. Rehearse upgrade and rollback. Do not
   overwrite a live checkout or switch while tasks are active.
2. Save the project's product-controls.json in knowledge, one workflow per product, and
   refresh graph-sources.json and the published graph. Activate the layout and register
   the session subjects. Install or audit product-gate.py for each enrolled checkout.
   Rebuild the adapter with architecture-supervisor.py enable --journal JOURNAL --project ID
   --adapter codex in the staged installation. Revalidate activation after hook changes.
3. Confirm the new hook definition in the client UI. On a normal prompt check graph context,
   workflow and migration-status for the intended product. Check a denied synthetic draft,
   permitted diagnostic and an unrelated lower-workflow product in the rehearsal.
   Missing hook events leave client acceptance open. Restore the prior package and route
   via the rehearsed switch rollback, retaining new evidence separately.

## Operating contract

Use the installed journal tools. The lead identifies each affected product, capabilities,
requirements, existing guarantees, decisions, callers and tests. Read graph-origin for the
relevant nodes. Add missing information using the project approval mechanism. Do not invent
approval or ask for another workflow instruction. Work with a clean pre-change revision.
Keep existing changes and the Git index on the original checkout. Prepare new models and
test drafts in the journal or task temporary area. A new product needs a baseline commit,
enrollment and a published graph first.

Run from the active journal with the actual session identity. The CLI uses CODEX_THREAD_ID
by default. A start file contains products and objective. An assignment may decompose work.
The formal input is a different object, for example {"product":"counter","plan":"increment"}.
The named plan lives in knowledge/product-plans under the project. Use [architecture models](product-architecture.md)
and [product controls](product-controls.md). W3 requires Lean and SMT. W4 adds graph-bound tests
with checked efficacy. W2 retains its assigned checks. Preparing tests, root and docs Markdown
or reStructuredText, and journal materials is independent of implementation approval.

```text
python infrastructure/deploy/tools/workspace.py --project ID --task TASK start --input START.json
python infrastructure/deploy/tools/workspace.py --project ID --task TASK preflight --input PLAN.json
python infrastructure/deploy/tools/workspace.py --project ID proof-debt
python infrastructure/deploy/tools/workspace.py --project ID monitor
```

Preflight validates scope under the journal lock, releases it for the host tool queue and
rechecks the saved decision, graph impact, plan, policy and checkout before recording results.
Keep a new plan ID for changed inputs. A failed or interrupted run leaves preparation pending.
The client consults the owning session and actual paths, including move destinations. Internal
refactors, fixes and new features all use the same rule. Direct writes through an arbitrary
program, other tools or outside a trusted client cannot be reliably classified. Use explicit
patch paths. The monitor detects observable unplanned changes. This is cooperative enforcement,
not filesystem isolation. Shared checkouts should have one writer. Use separate worktrees for
parallel edits to the same product.

Only passed checks or absent tools may proceed. Inaccessible bindings, incorrect versions,
broken processes, invalid proofs and counterexamples need repair. Inventory covers configured
runtimes, host and journal installations, PATH and selected conventional locations. It cannot
prove absence in arbitrary private directories. Configure nonstandard tools first.

For unverified work save the named plan, inputs and returned knowledge/workflow-debt file in
journal Git before editing. This record contains the original Git and Dolt revisions, scoped
hashes, outstanding obligations and available partial checks. After a local draft commit use
retain-revision with {"product":"counter"} as --input, then save the returned journal file.
Refresh graph pins. A successor reads proof-debt from Git, recovers the exact baseline,
rechecks the model locally and requalifies the implementation separately. Keep historical
debt records. They never become proof receipts. A historical unverified entry is not evidence
that later revisions lack proofs.

For a checked model stage the implementation and tests, generate the source graph with
product-development.py graph, stage the returned fragment and run product-gate.py check-staged.
Commit the exact tree. Run product-development.py test with --verified-plan and --test-id
for each W4 test, perform assigned acceptance, local developer and critic review and independent
primary review. Register the change and save Git/Dolt evidence. Refresh graph pins. Use end
with the saved journal and feature IDs through the normal manifest and machine route. A
workspace observation cannot replace the exact product record. A passing model proves
properties of its declared domain. Source correspondence checks and tests are additional
evidence, not a general proof of program equivalence.

## Distributed inputs and client recovery

W3/W4 read the graph manifest at each journal revision. Restore the matching
local product bindings before replay. The same composer joins historical Dolt
rows and current working rows separately with pinned Git objects. Review
missing contract links, obligations and architecture claims before requesting
approval. A graph reference alone never grants owner authority.

For an active registered Codex session missing its project hook, invoke
`python <active-journal>/infrastructure/deploy/tools/workspace.py --project <id> client-context`.
This reads fresh shared context without recording delivery or redirecting edits.
Reopen the reported root to receive hooks. Startup reference data can reach
delegated turns without a user prompt. Only actual prompt events count toward
prompt delivery. Never infer client trust from a successful explicit read.
