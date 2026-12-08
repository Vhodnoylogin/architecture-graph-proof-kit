# Architecture Graph & Proof Kit (AGPK)

**Чат-проект** is the owner's term for a group of sessions united by one project.

1. Resolve the active journal from `../local/paths.json` and branch `projects/<id>`.
   Read its `projects/<id>/AI.md` (legacy fallback: `CLAUDE.md`). Do not read foreign journals.
2. Read the mandatory shared rules: `infrastructure/admin/knowledge/architecture.md`.
3. Deployment and recovery: `infrastructure/deploy/knowledge/project-deployment.md`.
4. Layout migration: `infrastructure/deploy/knowledge/layout-transition.md`.
5. Nexus access: `infrastructure/admin/knowledge/nexus-access.md` requires
   human-paced, limited website browsing; the documented key-based API follows
   only Nexus's own API rules and limits.
6. Product repositories follow `infrastructure/admin/knowledge/release-branches.md`:
   release source on `main`, one active development branch, `src/main/` production
   source/resources, `src/test/` tests/fixtures and ignored `target/` outputs.
   Track source only, keep independent products in separate repositories with
   pinned shared-code dependencies, and safely retire obsolete merged branches.
   End-user archives contain runtime/install files and required notices; extra
   developer source/build instructions stay on GitHub, with matching source links.

`projects/<id>/` owns one journal. All chats may read the shared toolkit.
Only a direct owner task to change architecture authorizes shared edits.
Subject work and discovering a bug do not grant this authority. Follow
`infrastructure/deploy/knowledge/architecture-task-scope.md` before shared changes.
Project extensions: `infrastructure/admin/knowledge/project-extensions.md`.

Run computation locally. Git and Dolt store versions and completed evidence.
Follow the [shared execution rule](infrastructure/admin/knowledge/architecture.md#local-execution).

For durable claims about a rule, algorithm or invariant, use the default formal
verification workflow in [formal-verification.md](infrastructure/deploy/knowledge/formal-verification.md).
Follow the outcome of the declared check and retain separate evidence for observations.

For product work, run `product-development.py start` with the journal's product ID and checkout.
Use its requirements, dependency versions and feedback to choose tools and checks. For enrolled
products, follow the [required workflow](infrastructure/deploy/knowledge/product-controls.md)
to prove the design and review graph impact before editing. Check the implementation, register
it with `finish` and save the journal before pushing the product.

For Workflow 3, start from approved requirements and the
[product architecture graph](infrastructure/deploy/knowledge/product-architecture.md).
Connect modules and their contracts to the requirements, prove the applicable design
obligations in Lean, then test the exact implementation and run the planned product check.
The [local supervisor](infrastructure/deploy/knowledge/cycle-supervisor.md) tracks
enrolled work and reports the next missing stage, including work by the coordinator.
Use the [host resource queue](infrastructure/deploy/knowledge/resource-manager.md) for
local model, prover, test and external tool invocations.

For an explicitly assigned local worker task, use the [local agent roles](infrastructure/deploy/knowledge/local-agents.md) workflow with the approved source,
Lean target, graph scope and workstation binding. The coordinator reviews proposals and
uses the existing product gates and save procedure for accepted evidence.

Internal knowledge and agent reports use English; explicit human reports follow the owner's language.
Preserve entity names and original evidence. Read the relevant procedure before executing it.
`local/` and business repositories in `dev/` live beside the checkout, outside this Git.
Use `infrastructure/deploy/tools/paths.*` for paths.

Root `AGENTS.md` and `CLAUDE.md` are client entrypoints. Adapter sources live in `infrastructure/adapters/`.
