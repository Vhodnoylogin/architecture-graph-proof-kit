# Architecture Graph & Proof Kit (AGPK)

## Start in a chat

Use a checkout, extracted release or just this prompt.

> Разверни AGPK из https://github.com/Vhodnoylogin/architecture-graph-proof-kit.
> Прочти AGENTS.md и infrastructure/deploy/components/start.md. Если уже открыт
> проектный журнал, восстанови его по закреплённой версии. Иначе выясни цель,
> согласуй профиль, корень проекта и каталог инструментов. Отдельно спроси
> о регистрации общего хаба. Проверь результат и сообщи, что осталось недоступным.

AGPK is licensed under the [Apache License, Version 2.0](LICENSE).
The release ZIP includes the license at its root. Project journals, independent
extensions and external tools retain their own licensing terms.

For upgrades from releases before Apache-2.0 packaging, use the verified
**new source checkout** to run `infrastructure/deploy/tools/upgrade_rehearsal.py`
and update the package. Older readers reject the new ZIP member. The new
reader supports rollback archives and keeps the journal's own LICENSE intact.

AGPK helps a chat develop one application or several connected products. It keeps
decisions traceable, checks whether requirements can hold together and returns
verified results and open questions to the next developer.

| Logic — what to do | Tools — how to do it |
| --- | --- |
| Understand the request, inspect prior decisions and distinguish additions from replacements. | The lead model reads the scoped graph, writes the plan and assigns bounded tasks. |
| Check feasibility, conflicts and missing assumptions before implementation. | A graph analyst proposes changes. A critic challenges them. Lean and SMT check the stated model. The lead revises it when needed. |
| Implement the contract, test the actual application and review the evidence. | Local agents write code and tests. Independent critics inspect the same revision. Scripts bind results to inputs. The lead records the verdict. |
| Preserve work and return findings to the graph. | Git, Dolt, graph snapshots, evidence records and the activity monitor retain context. Ordinary work and local checkpoints remain available during verification. |

For a first installation, follow [Создание чат-проекта, начальные аксиомы и подключение моделей](https://github.com/Vhodnoylogin/architecture-graph-proof-kit/blob/develop/docs/initialize-chat-project.ru.md) in the source repository.

Work on the architecture itself through the [source development workflow](infrastructure/deploy/knowledge/architecture-development.md).
Use the [agent entrypoint](infrastructure/deploy/components/start.md) to deploy, restore,
upgrade or start applying AGPK. Installed journals link to it from the [common map](AI.md).

## Modules

The **core** defines graph semantics, verification and recovery. The **project module**
generates each project's maps, journal, graph roster and client setup. Project-specific
operations ship in a [separately pinned extension](infrastructure/admin/knowledge/project-extensions.md).
A **project journal** (проектный журнал) is one chat project's versioned record of decisions, evidence and work. Its coordinating
graph links those records to the graphs in product repositories. A published graph is a
rebuildable view of those exact versions.

Provision host runtimes locally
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
