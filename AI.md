# Architecture Graph & Proof Kit (AGPK)

A **чат-проект** groups sessions under one project. Use the active journal from
`../local/paths.json` and branch `projects/<id>`. Read its `projects/<id>/AI.md`
or legacy `CLAUDE.md`. Scope journal reads and writes to that project.

- [Agent entrypoint for AGPK](infrastructure/deploy/components/start.md)
- [Purpose, logic and tools](README.md)
- [Shared rules](infrastructure/admin/knowledge/architecture.md)
- [Deployment and recovery](infrastructure/deploy/knowledge/project-deployment.md)
- [Layout migration](infrastructure/deploy/knowledge/layout-transition.md)
- [Product repositories and releases](infrastructure/admin/knowledge/release-branches.md)
- [Project extensions](infrastructure/admin/knowledge/project-extensions.md)

All chats can read the toolkit. Shared edits require a
[direct architecture assignment](infrastructure/deploy/knowledge/architecture-task-scope.md)
from the owner. Run computations locally under the [shared execution rule](infrastructure/admin/knowledge/architecture.md#local-execution).
Git and Dolt version data and completed evidence.
Managed package recovery may restore absent files from the journal's exact pinned local archive;
changing the shared source or replacing altered files still requires the architecture workflow.

For durable claims, follow [formal verification](infrastructure/deploy/knowledge/formal-verification.md).
Retain the outcome of the declared check and separate evidence for observations.

The primary model interprets the owner's task, inspects the graph, prepares the plan and
instructions for local models, and decides how to proceed after reviewing their results.
It preserves the owner's decisions and distinguishes them from its own proposals.
Treat handoff notes as context. Check the owner's current instructions and the
scope of a recorded decision before carrying constraints into a different task.
For a journal-only verification chat, consult the journal graph and record
[report evidence](infrastructure/deploy/knowledge/distributed-graph.md) without inventing a product.
In Codex, use the [graph activity workflow](infrastructure/deploy/knowledge/cycle-supervisor.md#graph-activity-in-codex)
to consult the product graph before work and record the outcome afterward.
Use the product ID and checkout for the
[AGPK verification workflow](infrastructure/deploy/knowledge/cycle-supervisor.md#before-the-first-source-edit).
Keep reading, diagnosis, model and test preparation and local Git checkpoints available.
For managed W3/W4 implementation run workspace.py preflight on the clean baseline first.
A task or assignment alone cannot authorize source changes. Preserve existing drafts
and resolve missing requirements in the same chat. Carry formal debt across sessions.
Review requirements, dependency versions and feedback. For enrolled products, follow
[product controls](infrastructure/deploy/knowledge/product-controls.md) and the
[architecture and Lean guide](infrastructure/deploy/knowledge/product-architecture.md).
Review design reachability and impact before implementing it. Check the exact revision,
run applicable authorized acceptance, then use `finish` to register the verified result.
Save the journal before publishing the product.

In Workflow 4, prove the graph-linked test oracles with the plan. Use the
[local agent roles](infrastructure/deploy/knowledge/local-agents.md) for development
and first critique. Capture original and failing-control runs and have a separate
primary-model agent review the tested revision. Provide the approved source, Lean
target, graph scope and workstation binding to assigned local workers.

Use English for internal records and the owner's language for reports to the owner.
Preserve entity names and original evidence. Read the relevant procedure before use.
Keep `local/` and business repositories in `dev/` beside the checkout. Resolve paths
with `infrastructure/deploy/tools/paths.*`. Root `AGENTS.md` and `CLAUDE.md` are client
entrypoints. Adapter sources live in `infrastructure/adapters/`.

For new tests use the [dependent workflow](infrastructure/deploy/knowledge/workspace.md#independent-test-creation). Freeze the contract before delegating to a fresh writer.

See [graph publication](infrastructure/deploy/knowledge/graph-publication.md) for project-owned layouts, optional delivery on start/end, verified release assets and pinned archive recovery.
