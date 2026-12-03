# Chat-project architecture

Common tools, rules, adapters and migrations for groups of chats working on a project.
Work on the architecture itself through the [source development workflow](infrastructure/deploy/knowledge/architecture-development.md).
The [common map](AI.md) is the entry point when the toolkit is installed into a journal.

- [Architecture and administration](infrastructure/admin/README.md)
- [Deployment and recovery](infrastructure/deploy/README.md)
- [Adopt the package in a project](infrastructure/deploy/knowledge/project-adoption.md)
- [Pinned releases and data stores](infrastructure/deploy/knowledge/local-package.md)
- [Formal verification](infrastructure/deploy/knowledge/formal-verification.md)
- [Release and rollback](infrastructure/deploy/knowledge/releases.md)

Git and Dolt version project data and completed evidence. Run proofs, tests, package builds and
acceptance locally. Each release is bound to one source commit and the SHA-256 of the tested archive.
