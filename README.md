# Architecture Graph & Proof Kit (AGPK)

The `architecture-graph-proof-kit` package provides dependency graphs, formal verification,
deployment tools, rules and adapters for projects developed across multiple chats.
Work on the architecture itself through the [source development workflow](infrastructure/deploy/knowledge/architecture-development.md).
Use the [agent entrypoint](infrastructure/deploy/components/start.md) to deploy, restore,
upgrade or start applying AGPK. Installed journals link to it from the [common map](AI.md).

## Modules

AGPK ships its tools and guides in one versioned ZIP. Provision host runtimes locally
for the selected workflow. The [component catalog](infrastructure/deploy/components/components.json)
lists the modules, their tools and prerequisites.

1. [Core](infrastructure/deploy/components/core.md) covers package identity, deployment,
   maps, adapters, context and evidence checkpoints.
2. [Required components](infrastructure/deploy/components/required.md) cover the
   dependency graph and versioned Dolt database, including installation and verification.
3. [Recommended components](infrastructure/deploy/components/recommended.md) cover the solver,
   native Lean, local model roles, supervision and evidence triage. An enrolled workflow
   can require a component from this group.

## Reference

- [Package metadata](infrastructure/deploy/package-metadata.json)
- [Architecture and administration](infrastructure/admin/README.md)
- [Deployment and recovery](infrastructure/deploy/README.md)
- [Adopt the package in a project](infrastructure/deploy/knowledge/project-adoption.md)
- [Pinned releases and data stores](infrastructure/deploy/knowledge/local-package.md)
- [Formal verification](infrastructure/deploy/knowledge/formal-verification.md)
- [Local agent roles and deployment](infrastructure/deploy/knowledge/local-agents.md)
- [Product architecture graph and Lean](infrastructure/deploy/knowledge/product-architecture.md)
- [Architecture supervisor](infrastructure/deploy/knowledge/cycle-supervisor.md)
- [Host resource queue](infrastructure/deploy/knowledge/resource-manager.md)
- [Release and rollback](infrastructure/deploy/knowledge/releases.md)

Git and Dolt version project data and completed evidence. Run proofs, tests, package builds and
acceptance locally. Each release is bound to one source commit and the SHA-256 of the tested archive.
