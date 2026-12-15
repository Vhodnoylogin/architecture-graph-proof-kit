# AGPK's own product graph

[The canonical snapshot](graph-snapshot.json) records the shared toolkit's current
architecture at the product Git revision. [Development fragments](graph/) preserve
historical changes and corroborate matching current nodes and edges.
The initial import preserves fragment base IDs from local development branches.
Some of these revisions exist only in the original development repository.
A rebuild uses the pinned snapshot, its tracked fragments and the journal's
own pins. It does not fetch the local branches or use a fragment as proof of
the current implementation.

| Requirement | Observable contract |
| --- | --- |
| `agpk-lead-model-ownership` | The lead model interprets the owner's request, scopes tasks for local workers and decides what the evidence supports. Worker and checker results return to the same chat. |
| `agpk-advisory-client-policy` | Ordinary reads, edits, tests and local Git checkpoints work independently of an AGPK plan. Development branches transport authorized drafts by default. A project can narrow this list. An explicit AGPK check can report missing inputs or a counterexample. |
| `agpk-chat-graph-observation` | The Codex prompt hook supplies the bound product’s published graph overview. The supervisor records its timing, explicit queries and typed results in scope. Missing observations remain advisory. [Contract](chat-graph-observation.md) |
| `agpk-remote-checkpoints` | A local ID anchors history. An authorized operation can preserve it remotely. Confirm a journal backup only after reading back the selected Git commit and Dolt revision. Local work remains available during outages. |
| `agpk-dependency-compatibility` | [Consumer ranges](../../infrastructure/admin/knowledge/dependency-graph.md#declare-a-version-range) describe eligible releases. Exact references coexist. Report installation and execution only from evidence. |
| `agpk-exact-verification-evidence` | A verified delivery cites the exact requirements, proof, tested revision and review. A stale or incomplete receipt cannot establish a current result. |
| `agpk-project-scope` | A journal owns its chosen toolkit version, integrations and operating policy. Each installation uses identical core bytes. The installer generates a journal and product roster per project. Only explicit project operations load their separately pinned adapter. |
| `agpk-recoverable-working-state` | Preserve scoped working changes and records through a pause or interruption. Recovery identifies the retained input pins and continues from them. |
| `agpk-snapshot-provenance` | Assemble the graph from the pinned product Git tree and journal Git/Dolt pair. A folded view retains access to the original assertions and their provenance. |

To apply AGPK to itself, register `architecture-toolkit` with the repository's
HTTPS identity in an architecture journal. Pin the exact source commit with
`mode: snapshot` in that journal's graph manifest, and bind a local checkout.
Use a source checkout for the product binding. The runtime archive supplies
the graph commands and the journal pins the product source separately.
Use the [distributed graph commands](../../infrastructure/deploy/knowledge/distributed-graph.md)
to rebuild and query the generation. For example, the `requires` path from
`tested-product-delivery` to `agpk-requirements-approval` goes through
`pinned-product-proof`. The same relation from `local-git-checkpoints` to
`agpk-requirements-approval` has no path.

If a project observes a common defect, keep the local observation and its
context in the journal graph. Link that observation to the shared feature
when the reproduction identifies it. A reviewed correction then changes the
shared source graph. Each project can adopt the new pin separately.

## Revisions to earlier obligations

The remote checkpoint rule replaces the offline-only interpretation in the local identity
fragment at `604f464`. The delivery hook checks the tip of every protected destination.
This replaces the intermediate-commit rule recorded at `9140c92`. A graph snapshot can cite
a directly preceding tested implementation only through the saved manifest and matching
implementation tree. The explicit range audit remains available. Earlier snapshots retain
the exact text of superseded obligations.

## Campaign trace repair

The added specifies edges identify the governing requirement, not an acceptance.
Project scope governs installed components, verifier selection and machine bindings.
Exact evidence governs approval, composition, tests and map freshness. Recovery
covers journal drafts, transport and retained workspaces. Provenance includes
the local evidence chain and publication. The lead owns review decisions.
The advisory client contract also includes keeping background tools out of the
interactive console (REQ-AGPK-BACKGROUND-TOOLS-NO-CONSOLE).
