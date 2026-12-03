# Architecture of a чат-проект

**Чат-проект** is the owner's term for a group of sessions united by one project.

1. Resolve the active journal from `../local/paths.json` and branch `projects/<id>`.
   Read its `projects/<id>/AI.md` (legacy fallback: `CLAUDE.md`). Do not read foreign journals.
2. Read the mandatory shared rules: `infrastructure/admin/knowledge/architecture.md`.
3. For a journal with `architecture-lock.json`, follow the [local package procedure](infrastructure/deploy/knowledge/local-package.md).
   For an earlier journal with embedded tools, follow `infrastructure/deploy/knowledge/project-deployment.md`.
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

`projects/<id>/` owns one journal. Its pinned Git/Dolt snapshot contains knowledge, evidence and the coordinating graph.
The separate architecture source repository owns `infrastructure/`. Build local releases from its `main`.
Packaged journals use verified local copies at the existing tool and adapter paths. All chats may read the toolkit.
Only a direct owner task to research and change architecture authorizes shared edits.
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

Internal knowledge and agent reports use English; explicit human reports follow the owner's language.
Preserve entity names and original evidence. Read the relevant procedure before executing it.
`local/` and business repositories in `dev/` live beside the checkout, outside this Git.
Use `infrastructure/deploy/tools/paths.*` for paths.

Root `AGENTS.md` and `CLAUDE.md` are client entrypoints. Adapter sources live in
`infrastructure/adapters/`. The package installs their copies for the active session.
