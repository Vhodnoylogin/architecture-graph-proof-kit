# AI Project Meta

Знания и инструменты чат-проектов — групп сессий, объединённых одним проектом.

Начни с [AI.md](AI.md): активный проект, границы данных и порядок чтения.

- [projects/](projects/) — собственные карты, знания, журналы и расширения чат-проектов.
- [infrastructure/admin/](infrastructure/admin/README.md) — общая архитектура и инструменты работы с ней.
- [infrastructure/deploy/](infrastructure/deploy/README.md) — развёртывание, сохранение и восстановление.
- [Формальная проверка знаний](infrastructure/deploy/knowledge/formal-verification.md) — установка Z3, режимы и проверка утверждений.
- [Версионируемые строки в Dolt](infrastructure/deploy/knowledge/dolt-storage.md) — рабочее хранилище и восстановление проекта.
- [Перенос действующего проекта](infrastructure/deploy/knowledge/existing-project-rollout.md) — отдельная временная инструкция.
- [Переход на новую раскладку](infrastructure/deploy/knowledge/layout-transition.md) — отдельная миграция проектов.

Бизнес-репозитории, живые базы, исходные медиа и кеши находятся вне этого Git.
AGENTS.md/CLAUDE.md — краткие входы клиентов; .claude/settings.json — вход облачного адаптера.
Навыки и агенты хранятся в infrastructure/adapters и устанавливаются в папку сессии.
.github, .gitignore и .gitattributes имеют обязательные корневые адреса.

Проверки привязываются к SHA и выполняются на рабочей машине.
```text
python infrastructure/admin/tools/release-verify.py --commit <полный SHA>
```
Selftest использует временный локальный origin и изолированные копии.
[Правила выпуска](infrastructure/deploy/knowledge/releases.md)
