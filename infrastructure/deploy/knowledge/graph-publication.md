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
SHA-256. Creation checks main and tag and creates only a draft. Upload assets
separately and repeat to check reported digests. No automatic release promotion.
This is an explicit adapter, not a background poller. Provider requests cannot
enforce atomic compare-and-swap across multiple machines. Use one publisher.

