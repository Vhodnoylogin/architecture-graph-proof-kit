# Развёртывание и синхронизация AGPK

`deploy` содержит общие инструменты и знания для новой машины, восстановления состояния и синхронизации проекта.

- `tools/init-project.py` — развернуть или восстановить проект на ПК и в облаке.
- `tools/save.py` — сохранить, получить и отправить работу между машинами.
- [Формальная проверка знаний](knowledge/formal-verification.md) — установка инструментария, проверка утверждений проекта и общая проверка жизненного цикла решений.
- [Версионирование базы в Dolt](knowledge/dolt-storage.md) — рабочая база, синхронизация и восстановление.
- [Развёртывание и обновление пакета AGPK](knowledge/project-adoption.md).
- [Локальные агенты и проверка машинных профилей](knowledge/local-agents.md).
- [Архитектура продукта и доказательство контрактов в Lean](knowledge/product-architecture.md).
- [Надзор за циклом разработки](knowledge/cycle-supervisor.md).
- [Единая очередь локальных ресурсов](knowledge/resource-manager.md).
- [Миграция прежнего журнала на прямой Dolt](knowledge/existing-project-rollout.md).
- `tools/paths.*` — определить общие пути и подключить расширения проекта.
- `tools/claude_harness.py`, `tools/hooks/claude_*.py` — адаптер навыков и хуков Claude Code.
- `tools/codex_harness.py`, `tools/hooks/codex_autosave.py`, `knowledge/codex.md` — карта, навыки и хуки Codex.
- `tools/codex_sessions.py` — явный локальный экспорт собственной беседы и метрики Codex.
- `tools/save_lock.py`, `save_network.py`, `save_state.py`, `storage_io.py`, `timestamps.py` — отдельные механизмы сохранения.
- `tools/claude_tokens.py`, `knowledge/claude-code.md` — анализ журнала и описание конкретной AI-интеграции.
- `knowledge/project-deployment.md` — процедуры, параметры и восстановление после сбоев.
- `knowledge/releases.md` — кандидат релиза, проверки, перевод проекта и согласованный возврат.

Оба общих набора (`deploy` и `admin`) поставляются вместе: сохранение использует каталог и журнал из `admin`. Совместимые имена внутри `infrastructure/admin/tools/...` перенаправляются в `infrastructure/deploy/tools`. Старые корневые команды admin/tools и deploy/tools требуют отдельного перехода по layout-transition.md.

Прямые архитектурные задачи — [architecture-task-scope.md](knowledge/architecture-task-scope.md);
полнота экспорта и снимки — [verified-snapshots.md](knowledge/verified-snapshots.md).
