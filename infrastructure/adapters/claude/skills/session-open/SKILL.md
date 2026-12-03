---
name: session-open
description: Развернуть сохранённую сессию и продолжить цель projects/<id>/goals/<цель>/goal.md на рабочей машине. Звать, когда просят развернуть или продолжить сессию или цель.
---

# Развернуть сессию

Сессию продолжают по файлу цели `projects\<id>\goals\<цель>\goal.md`, а не по беседе: беседа осталась там, где шла.
Сохраняют сессию навыком session-save.

1. **Проект на машине.**
   - ПК, проект развёрнут (в корне есть `wt-ai-project-meta\`) — работу других машин приносит хук перед
     каждым запросом; хука нет — `save.py --pull`. В `local\paths.json` нет `idPrefix` — допиши, иначе id строк базы
     совпадут с другим ПК:

         python -c "import json,time;p='local/paths.json';c=json.load(open(p,encoding='utf-8-sig'));c.setdefault('idPrefix',int(time.strftime('%y%m%d%H%M%S',time.gmtime())));open(p,'w',encoding='utf-8').write(json.dumps(c,ensure_ascii=False,indent=2))"

   - ПК без проекта — навык deploy-project с тем же `<id>`: это восстановление.
   - Для журнала из прежней облачной сессии примени навык cloud-session и продолжи
     на рабочей машине.
2. **Найти цель.** Цели своего проекта с заглавием и статусом — с сервера, с работой всех машин. `<id>` — свой
   проект (`projectId` в `local/paths.json`); чужие проекты и их папки, пришедшие с `main`, для проекта не
   существуют:

       git -C wt-ai-project-meta fetch -q origin
       git -C wt-ai-project-meta grep -e "^# " -e "^Статус:" origin/projects/<id> -- "projects/<id>/goals/*/goal.md" | sed "s|^origin/projects/[^:]*:||; s|/goal.md:| |"

   - Имени нет — покажи цели проекта и спроси, какую.
   - Цели с таким именем в проекте нет — скажи владельцу: чужие проекты этот чат не видит, цель разворачивают в
     её проекте (README, «Команды чатам»).
3. **Прочитать** `wt-ai-project-meta/projects/<id>/goals/<цель>/goal.md` целиком (он не больше 3500 символов); остальное —
   по ссылкам и когда понадобится. Прошлое цели — `goals/<цель>/log.md`: поиском (`ledger.py search`) или с
   конца диапазоном, не целиком. «Требует» ПК, а здесь облако — скажи, что из цели здесь недоступно. Файла цели мало — журнал
   сессии: `grep -l "^Цели:.*<цель>" wt-ai-project-meta/projects/<id>/sessions/*.md`, последний — с конца, диапазоном.
4. **Взять.** Почта и доска цели:

       python wt-ai-project-meta/infrastructure/admin/tools/ledger.py msg inbox <цель>
       python wt-ai-project-meta/infrastructure/admin/tools/ledger.py runs <цель>
       python wt-ai-project-meta/infrastructure/admin/tools/ledger.py decisions <цель> -n 5
       python wt-ai-project-meta/infrastructure/admin/tools/ledger.py journal-add <цель> взял goals/<цель>/goal.md "<машина>"
       python wt-ai-project-meta/infrastructure/deploy/tools/save.py "сессия <цель>: взята" --push

   Для работы над продуктом из рабочей копии выполни
   `python infrastructure/deploy/tools/product-development.py start <product-id> "<задача>" --goal <цель> --product-checkout <repo>`.
   Используй требования, версии поставщиков, входящие изменения и открытые замечания для выбора
   предметных инструментов и проверок. При ошибке бюджета повтори запрос с указанным `--max-chars`.
   При заданном `controls` зафиксируй решение и выполни формальный `product-development.py plan`
   до правки исходников по `infrastructure/deploy/knowledge/product-controls.md`.
5. **Владельцу** — до пяти строк: цель, состояние, следующий шаг. Затем выполняй «Следующий шаг», если он не
   ждёт решения владельца.

Имя цели — это «кто» в журнале, почте и на доске. Вехи и уход — навык session-save.
