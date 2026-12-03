---
name: codex-project-open
description: Продолжить работу в сохранённом чат-проекте Codex на этой или новой машине; найти цель, решения и входящие сообщения.
---

Определи рабочую копию хранилища и активный id по local/paths.json или ветке projects/<id>.
Прочитай AI.md и карту собственного журнала (projects/<id>/AI.md, иначе CLAUDE.md как документ).
Найди текущую цель и последний отчёт. Для работы над продуктом вызови
`python infrastructure/deploy/tools/product-development.py start <product-id> "<вопрос>" --product-checkout <repo>`.
Передай `--goal <id>`, если есть сохранённая цель. Прочти требования, версии поставщиков,
входящие изменения и открытые замечания, чтобы выбрать предметные инструменты и проверки.
Если `controls` задано, до правки исходников оформи решение, проверь утверждённые требования
и влияние на граф, затем выполни `product-development.py plan <plan.json> --product-checkout <repo>`.
Формат и порядок работы описаны в `infrastructure/deploy/knowledge/product-controls.md`.
Для остальных задач используй `infrastructure/admin/tools/context.py pack`.
При ошибке бюджета повтори тот же запрос с указанными флагами `retryArgs`.
Разбери спорные решения до того, как использовать их как правила.
Входящие — общий реестр infrastructure/admin/tools/ledger.py; сначала прочитай справку нужной команды.
При отсутствующей базе восстанови текстовую выгрузку infrastructure/deploy/tools/db-export.py --restore
до первой записи; не пересоздавай существующий журнал. Обновление веток и переход схемы выполняй
в рамках поручения владельца и infrastructure/deploy/knowledge/releases.md.
Специфика клиента и установка — infrastructure/deploy/knowledge/codex.md. Чужие журналы не открывай.
