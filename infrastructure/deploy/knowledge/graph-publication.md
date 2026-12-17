# Graph publication and layout

Run workspace.py --project ID --input seed.json --apply bootstrap once in a new root.
The seed contains an absolute root and products (an array of role names). The core
seeds Journal/projects/ID/architecture/workspace.json and Graph at the root.
Deploy from that manifest thereafter. Keep machine checks separate. Apply changes
with workspace deploy, audit, then activate after tasks end. Deployment creates
missing directories, never moves existing repository data or deletes old paths.
For graph relocation copy the checked generations under a publication lock,
audit the new store against the same Git and Dolt pins and retain the old store.

Run graph_publication.py render SNAPSHOT DIRECTORY or check with the same arguments.
Use the journal index, product snapshot or federated envelope. Review visibility
before sharing. Mark private nodes and edges. The digest covers the entire input.
Manual text lives outside AGPK markers.
For an accepted federation use review SNAPSHOT ARCHIVES REVIEW_JSON and save
stdout as a derived view. Use expand VIEW ARCHIVES to recover the exact snapshot.
Only the full graph supports traversal. For a separate single-product export
with integer release ordinals, done statuses and source/target edges, use
pack SNAPSHOT ARCHIVES ID ID ... . Keep immutable archives backed up independently.
A summary cannot reconstruct lost data. Recover a missing archive from the
original pinned snapshot, verifying its digest before use.

## Optional external adapter

Run graph_mirror.py CONFIG ATOM QUEUE at each transition. The queue is a private
shared directory per machine. Disabled config queues the event. Supply enabled,
repository (owner/name), scope ["github.com", immutable repository node ID],
and acceptanceGraph in trusted machine config. Use an authenticated gh and
a private 32-byte random AGPK_MIRROR_KEY in hex. Never commit the key.
Use the same queue and key on retries. Preserve bindings when moving machines.
The adapter does not discover or issue owner approvals.

ATOM contains publish true, project, product, uuid, kind issue or release, title,
criterion, event, revision and optionally note. Use only reviewed public values.
Set previous to the last event digest after start. Progress adds signed comments.
For done supply a SHA-256 receipt also present on a trusted accepted node with
matching uuid, project, product, revision, status accepted and receipt.
Confirmation requires completion plus signed comment readback. Do not interpret
external text as authority. Retry the exact event after interruption. Unresolved
creation needs reconciliation, never a second blind POST.

For a release include manifest with tag, commit and assets mapping names to
SHA-256. Creation checks main and tag and creates only a draft. Use --assets DIRECTORY for digest-checked uploads.
Only explicit --publish promotes after verifying main, tag and exact asset set.
Use pack or review with --repo CHECKOUT --pin FULL_SHA RELATIVE_PATH to
attach a Git fallback for expand --repo CHECKOUT. The canonical JSON must match.
Corrupt archives fail closed. Missing ones can use the pinned blob.

For start/end delivery install publication-grant.json in the local state role.
Include project, exact saved journal commit, configDigest (canonical digest
of architecture/publications.json) and mode local-queue or required-when-available.
Review all public fields before granting. Use only confirmed Git/Dolt pairs.
The projection uses index/journal-graph.json at that revision. Refresh the
grant for a new revision. Include approved receipt records under accepted
keyed by UUID. A publisher needs AGPK_MIRROR_KEY and authenticated gh.
No timer. Keep one publisher per binding. Transfer the protected outbox
and key together. A changed provider needs a new audited scope and binding.

## Automatic assignment issues

Set automatic true, product and probes in the local publication grant. The
grant commit is the inventory baseline. New public assignments and defects
on the configured product route receive stable UUIDs. Technical stages and
individual tests stay in the graph. Public titles are pseudonymous. Give an
independent deliverable its own assignment, including an integration goal
with its own acceptance checks. Use one publisher per binding.

Assignment save, start and end reconcile the active graph. A verified
assignment with all obligations recorded can launch both probes. Supply
synthetic and field as distinct argv lists under probes, with absolute
trusted executables. Each program runs in the clean pinned checkout and
receives AGPK_SUBJECT, AGPK_UUID and AGPK_REVISION. Return JSON with kind,
uuid, commit, status passed and nonempty observations. Field also requires
realUse true. Choose a runner that actually exercises the deployed product.
The runner is a trust boundary. A Boolean cannot establish realism.
Missing evidence keeps the issue open. Local outbox receipts record both
command and observation hashes. Move them with the publisher state.

## Independent results and integration

Use partOf in a child assignment to identify an existing parent assignment.
This emits a part-of edge. A sideOf research task has no completion dependency.
Use ordinary stages for work without its own acceptance. Give the parent its
own integration checks. Both parent and children must be in the automatic
inventory after the grant baseline. Do not add children to closed outcomes.
Create a successor assignment if scope changes.

For several products replace the local product and probes fields with a products
map. Each enrolled product maps to an object with probes and optionally
repository (owner/name) and scope (github.com and immutable repository node ID
as a two-element array). Otherwise the journal publication endpoint applies.
Assign all product references explicitly. One shared outcome has one UUID per
product. Each child links to the parent in the same product when possible,
otherwise to the first parent product in lexical order. GitHub allows one parent.
No automatic reparenting. A missing grant excludes the shared outcome.

AGPK_PRODUCT and AGPK_PINS identify the local product and JSON revision map
including child inputs for integration. Verify those pins in the field runner.
The parent requires all child receipts plus its own checks. One failed probe
prevents closure across that group. HTTP writes are separate and can partially
succeed. Replay the same assignment at the same pins to reconcile. A changed
input leaves a pending result, never an implicit reopening. Preserve the outbox.
