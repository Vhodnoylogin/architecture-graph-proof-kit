# Architecture Graph & Proof Kit (AGPK)

A **чат-проект** groups sessions under one project. Use the active journal from
`../local/paths.json` and branch `projects/<id>`. Read its `projects/<id>/AI.md`
or legacy `CLAUDE.md`. Scope journal reads and writes to that project.

- [Agent entrypoint for AGPK](infrastructure/deploy/components/start.md)
- [Shared rules](infrastructure/admin/knowledge/architecture.md)
- [Deployment and recovery](infrastructure/deploy/knowledge/project-deployment.md)
- [Layout migration](infrastructure/deploy/knowledge/layout-transition.md)
- [Nexus access](infrastructure/admin/knowledge/nexus-access.md)
- [Product repositories and releases](infrastructure/admin/knowledge/release-branches.md)
- [Project extensions](infrastructure/admin/knowledge/project-extensions.md)

All chats can read the toolkit. Shared edits require a
[direct architecture assignment](infrastructure/deploy/knowledge/architecture-task-scope.md)
from the owner. Run computations locally under the [shared execution rule](infrastructure/admin/knowledge/architecture.md#local-execution).
Git and Dolt version data and completed evidence.

For durable claims, follow [formal verification](infrastructure/deploy/knowledge/formal-verification.md).
Retain the outcome of the declared check and separate evidence for observations.

Run `product-development.py start` with the product ID and checkout. Review requirements,
dependency versions and feedback. For enrolled products, follow
[product controls](infrastructure/deploy/knowledge/product-controls.md) and the
[architecture and Lean guide](infrastructure/deploy/knowledge/product-architecture.md).
Prove the design and review impact before editing. Check the exact implementation,
run applicable authorized product acceptance, then register the change with `finish`
and save the journal before publishing the product.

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
