# From a development request to a product plan

## Responsibilities

A direct development request starts intake. The lead model interprets the current
user text, distinguishes questions and attached material, and runs the operation.
Creating a conversation alone grants nothing. A prompt digest records the session
and activation, not intent or authority. The model prepares every command and input.
The owner only chooses missing policy and approves substantive requirements.
An SSH signer controlled independently of the agents is the trust boundary.

Use an existing local Git checkout under the project root with a baseline commit
and a verifiable origin. For a new repository prepare its initial commit before
enrollment. The coordinator saves the owner-selected default in
`knowledge/product-defaults.json` (for example `{"workflow":4,"products":{"reader":2}}`).
Product controls take precedence. Do not infer a policy from neighbouring products.

Use the installed journal's `infrastructure/deploy/tools/workspace.py` with
`--project ID --task TASK enroll-product --input request.json --apply`.
The model supplies `{"intent":"develop","request":"<current hook digest>","product":"counter",
"title":"Counter","checkout":"Repositories/counter","objective":"Implement a counter"}`.
Preview without --apply. The operation checks the current Codex thread, origin, product
identity and scope. It saves the Dolt product, Git source and policy in a scoped commit,
installs the checkout gate, refreshes the graph, adds the local route and starts a task.
Preserve the returned project manifest in deployment settings for future installations.
Changing the layout waits for active tasks to end. Preserve pending registry edits and
Dolt drafts, reconcile them and retry. If binding fails after the journal save, retain
the saved registration, correct the local binding and retry the same request.
No implicit push or approval occurs.

## Initial deployment, upgrade and recovery

Use the component start guide. Back up the exact journal pair and local enrollment,
rehearse the package change and rollback, then inspect workflowReadiness after staging,
switch and activation. Repeat `--project ID workflow-readiness` after any repair.
A successful route or file installation alone says nothing about product readiness.
Readiness checks the committed graph, policy and modeled inputs. Verify checkouts,
hooks and client delivery separately with audit and migration-status. A ready product
still needs a change-specific preflight. W2 uses its declared checks and acceptance
scenario. W3 adds proof and W4 adds projected test judgments and efficacy checks.

The lead model saves requirements, transitive premises and obligations, links them
through specifies, defines and checked-by in the journal graph, and prepares contract
documents and architecture models in knowledge/product-architecture. Resolve any
missing features before review. Split unrelated specifications into distinct files.
Readiness generates a review for pending products. To choose a subset use
`--project ID owner-review --input selection.json` with `{"products":["counter"]}`.
Show the owner the returned summary, exact commit and the review document. Explain
the guarantees, assumptions, dependencies and model boundaries in their language.

Enroll the public line `project-owner ssh-ed25519 PUBLIC_KEY` once through a trusted
channel in `local/product-authority/ID.products.allowed-signers` beside the journal.
Protect this file and legacy enrollment against agent writes using OS permissions.
The owner or an independent signing service approves the exact review file with
`ssh-keygen -Y sign -f OWNER_KEY -n agpk-product-baselines-v1 REVIEW_FILE`.
Keep the private key outside the agent account. A chat reply alone cannot replace a signature.
The lead model then runs `--project ID owner-register --apply --input registration.json`
with `{"review":"<returned token>"}`. Inspect readback and generation. Retry the same
operation after an interrupted refresh. If selected inputs changed, regenerate review.
The current approval lives under knowledge/owner-approvals by product. Git retains
previous signed batches. A signed product supersedes the old local SHA for that product.
Keep old local approvals until every product has transitioned. Original project-wide
signed mode retains its manifest guard. Retire that enrollment through the owner only
after validating all replacement signatures. On another machine restore the public
key through an independent trusted source. Never infer trust from the cloned journal.

## Plan revisions

The lead model creates and revises the assignment graph and one scoped technical plan
per change in knowledge/product-plans. Use product-prefixed unique IDs within the
journal. Critics review meaning, missing cases and correspondence. Lean and SMT check
the specified propositions. The tools cannot decide whether a requirement is useful.
After a receipt, use a new plan ID and repeat preflight. The task records previous
attempts per product and includes the current plan digest in its end receipt.
The journal assignment tracks recorded steps separately from verified implementations.
End requires exact product evidence or explicit debt. A new goal starts a new assignment
and plan. Reuse the owner baseline while its scope remains valid. An absent tool permits
only explicit unverified debt. Repair inaccessible or broken tools before proceeding.

## Machine tools and shared writes

Run `python infrastructure/deploy/tools/tool_hub.py survey`. It reports the host
toolchains directory, CPU, memory, visible GPUs, free space, discovered candidates,
profiles and shared queue. Windows defaults to %LOCALAPPDATA%/AGPK/host/toolchains.
Use one AGPK_HOST_STATE per workstation account across all projects. Use formal-install.py
for pinned Z3 and the existing Dolt installer. Install other reviewed distributions under
the suggested root. Bind an executable with `tool_hub.py bind NAME PATH SHA256 --cpu-slots 1
--ram-mib 512`. Add --lean-version for a Lean binding. GPU jobs declare --vram-mib and
--gpu. Disk reservations need --disk-path and --disk-bytes. Run independent instances
with `tool_hub.py run --project ID NAME ARGS`. Profiles declare budgets. The shared
queue controls admission and releases tickets on exit. It does not impose an OS memory cap.
No periodic scan is scheduled.

Known editor destinations are claimed for active tasks. For opaque commands first run
`workspace.py --project ID --task TASK claim --input paths.json` with
`{"paths":["Journal/projects/demo/knowledge/domain.md"]}` relative to the project root.
Use release=true for explicit handoff. Completed tasks release on the next ledger access.
Interrupted tasks retain claims. External files and unreported writes are outside coordination.
