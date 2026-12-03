---
name: deploy-project
description: Развернуть новый чат-проект или восстановить существующий на другой машине (init-project.py). Звать, когда просят развернуть архитектуру, завести проект или перенести его на другой ПК.
---

# Развернуть или восстановить чат-проект

Команда владельца чату, открытому в корне (README, «Команды чатам»):

> Разверни чат-проект `<id>` в этой папке по навыку deploy-project. Хранилище —
> https://github.com/Vhodnoylogin/ai-project-meta.git, клон — `<путь>`; клона нет — склонируй туда.

Клон один на все чат-проекты машины. Восстановление и вычисления выполняются на рабочей машине.

Одна команда в корне (папка сессий; её имя — имя проекта, из него `<id>`: строчные латинские, цифры, дефис;
не выводится — `--id`):

    python <репозиторий>\infrastructure\deploy\tools\init-project.py [--id <id>] [--name "Название"]

Что делает (повторный запуск ничего не перезаписывает):
1. Подтягивает `main` из origin (ff-only). Если обновилась сама развёртка, перезапускается.
2. Ветка `projects/<id>` от `origin/main`. Если она уже есть в origin, это восстановление: ветка берётся как есть.
3. Рабочая копия `<корень>\wt-ai-project-meta` (`git worktree`).
4. Карта проекта `projects\<id>\CLAUDE.md` из шаблона плюс её копия в корне. В `<корень>\.claude\` —
   `settings.json` (`claudeMdExcludes`, хуки `claude_guard.py` и `claude_autosave.py`) и копии навыков и подагентов (`claude_harness.py`).
5. Журнал `projects\<id>\` с заготовками точек расширения: `tools\paths_ext.*`, `index\db-sets.json`,
   `index\catalog-hints.json`, `knowledge\tags.md`.
6. `local\` (там же `idPrefix` — свой диапазон id строк базы у машины) и база. Если выгрузка есть в ветке,
   база восстанавливается из неё.
7. Первый коммит и отправка (`save.py --push`).

После развёртки от человека нужно только содержание. Карта проекта: чем занят проект, где данные, какие правила
(не больше 3500 символов, навык map-edit). Ещё свои пути и свои теги. Продолжить сохранённую сессию — навык
session-open.

Проверка:

    git -C wt-ai-project-meta status -sb                           ветка projects/<id> следит за origin
    python wt-ai-project-meta/infrastructure/deploy/tools/db-export.py --check     выгрузка совпадает с базой
    python wt-ai-project-meta/infrastructure/admin/tools/ledger.py journal 3

- Репозиторий может лежать где угодно: путь к нему называют один раз, при развёртке.
- Переехал корень или репозиторий — `git worktree repair`.

Подробности и грабли — `infrastructure\admin\knowledge\chat-project-storage.md`, разделы «Развернуть в новом проекте» и «Грабли».
