#!/bin/bash
# Единая точка, где скрипт узнаёт все пути.
# теги: пути, инструменты
#   source "$(dirname "${BASH_SOURCE[0]}")/paths.sh"
#   "$P_ROOT" "$P_PROJECT" "$P_REPO" "$P_REPO_PROJECT" "$P_TOOLS" "$P_INDEX" "$P_KNOWLEDGE"
#   "$P_HISTORY" "$P_CHATS" "$P_DB" "$P_LOCAL" "$P_SCRATCH" "$P_DEV" "$P_ADMIN_KNOWLEDGE"
#   "$P_LOCAL_CHATS" "$P_LOCAL_HISTORY" "$P_PYTHON" - те же, что P в paths.py и $Paths в paths.ps1
# Раскладка выводится от расположения файла: <корень>/<репо>/infrastructure/deploy/tools/paths.sh.
# <корень> - корень чат-проекта, не под git: копия общей карты, <проект> (папка чат-проекта (распознаётся картой адаптера)),
# <репо> (ai-project-meta: AI.md, адаптеры, admin и deploy из main, <id> - журнал активного проекта),
# local (временное), dev (разработка под своим git). Активный проект - projectId из local/paths.json,
# иначе ветка git projects/<id>, иначе единственный журнал в дереве, иначе имя папки проекта.
# Предметной области здесь нет: свои переменные
# проект добавляет файлом projects/<id>/tools/paths_ext.sh - он подключается последним.

P_DEPLOY_TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
P_DEPLOY="$(dirname "$P_DEPLOY_TOOLS")"
P_DEPLOY_KNOWLEDGE="$P_DEPLOY/knowledge"
P_REPO="$(dirname "$(dirname "$P_DEPLOY")")"
P_ADMIN="$P_REPO/infrastructure/admin"
P_ADMIN_TOOLS="$P_ADMIN/tools"
P_ADMIN_KNOWLEDGE="$P_ADMIN/knowledge"
P_ROOT="$(dirname "$P_REPO")"
P_LOCAL="$P_ROOT/local"
_repo_name="$(basename "$P_REPO")"

# папка чат-проекта (распознаётся картой адаптера): ключ appFolder, иначе сам корень (в нём CLAUDE.md), иначе подпапка с CLAUDE.md
P_PROJECT="$P_ROOT"
_app_folder=""
if [ -f "$P_LOCAL/paths.json" ]; then
    _app_folder="$(sed -n 's/.*"appFolder"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$P_LOCAL/paths.json" | head -1)"
    P_PYTHON="$(sed -n 's/.*"python"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$P_LOCAL/paths.json" | head -1)"
fi
[ -n "$P_PYTHON" ] || P_PYTHON=python
if [ -n "$_app_folder" ] && [ -d "$P_ROOT/$_app_folder" ]; then
    P_PROJECT="$P_ROOT/$_app_folder"
elif [ ! -f "$P_ROOT/CLAUDE.md" ]; then
    for d in "$P_ROOT"/*/; do
        n="$(basename "$d")"
        case "$n" in local|dev|store|"$_repo_name"|.*) continue;; esac
        if [ -f "$d/CLAUDE.md" ]; then P_PROJECT="${d%/}"; break; fi
    done
fi

# активный проект: projectId из конфига, иначе ветка git (кроме main), иначе единственный журнал
# в рабочем дереве, иначе имя папки проекта
P_PROJECT_ID=""
if [ -f "$P_LOCAL/paths.json" ]; then
    P_PROJECT_ID="$(sed -n 's/.*"projectId"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$P_LOCAL/paths.json" | head -1)"
fi
if [ -z "$P_PROJECT_ID" ]; then
    _b="$(git -C "$P_REPO" rev-parse --abbrev-ref HEAD 2>/dev/null)"
    case "$_b" in
        ""|main|HEAD) ;;
        projects/*) P_PROJECT_ID="${_b#projects/}" ;;
        */*) ;;                                   # ветка облачной сессии claude/... id не несёт
        *) P_PROJECT_ID="$_b" ;;                  # прежняя раскладка: ветка и есть id
    esac
fi
if [ -z "$P_PROJECT_ID" ]; then
    # журнал - папка верхнего уровня со своим CLAUDE.md; в ветке проекта она одна. Журнал, пришедший
    # с main (repo-admin с 28.09.2026), не свой: иначе сессия от main писала бы в чужой проект
    _main="$(git -C "$P_REPO" ls-tree -d --name-only origin/main projects/ 2>/dev/null || git -C "$P_REPO" ls-tree -d --name-only main projects/ 2>/dev/null)"
    _legacy_main="$(git -C "$P_REPO" ls-tree -d --name-only origin/main 2>/dev/null || git -C "$P_REPO" ls-tree -d --name-only main 2>/dev/null)"
    _j=""; _jn=0
    for d in "$P_REPO"/projects/*/; do
        n="$(basename "$d")"
        case "$n" in admin|deploy|local|dev|store) continue;; esac
        printf '%s\n' "$_main" | grep -qxF -- "projects/$n" && continue
        printf '%s\n' "$_legacy_main" | grep -qxF -- "$n" && continue
        if [ -f "$d/CLAUDE.md" ] || [ -f "$d/AI.md" ]; then _j="$n"; _jn=$((_jn + 1)); fi
    done
    [ "$_jn" = 1 ] && P_PROJECT_ID="$_j"
fi
[ -n "$P_PROJECT_ID" ] || P_PROJECT_ID="$(basename "$P_PROJECT" | tr 'A-Z ' 'a-z-')"
if ! printf '%s\n' "$P_PROJECT_ID" | LC_ALL=C grep -Eq '^[a-z0-9][a-z0-9-]*$'; then
    echo 'неверный id чат-проекта' >&2; return 1
fi
case "$P_PROJECT_ID" in admin|deploy|infrastructure|projects|local|dev|store) echo 'неверный id чат-проекта' >&2; return 1;; esac
if [ -f "$P_REPO/$P_PROJECT_ID/AI.md" ] || [ -f "$P_REPO/$P_PROJECT_ID/CLAUDE.md" ]; then
    echo 'обнаружен прежний журнал; требуется отдельная миграция' >&2; return 1
fi
if [ -L "$P_REPO/projects" ] || [ -L "$P_REPO/projects/$P_PROJECT_ID" ]; then
    echo 'журнал не должен ссылаться на другую папку' >&2; return 1
fi
P_REPO_PROJECT="$P_REPO/projects/$P_PROJECT_ID"   # журнал активного проекта: всё его версионируемое

P_TOOLS="$P_REPO_PROJECT/tools"
P_INDEX="$P_REPO_PROJECT/index"
P_KNOWLEDGE="$P_REPO_PROJECT/knowledge"
P_HISTORY="$P_REPO_PROJECT/history"
P_CHATS="$P_REPO_PROJECT/chats"
P_INDEX_DATA="$P_LOCAL/index"
P_DB="$P_INDEX_DATA/index.db"
P_SCRATCH="$P_LOCAL/scratch"
P_LOCAL_CHATS="$P_LOCAL/chats"
P_LOCAL_HISTORY="$P_LOCAL/history"
P_DEV="$P_ROOT/dev"

mkdir -p "$P_SCRATCH" "$P_INDEX_DATA" "$P_LOCAL_CHATS" "$P_LOCAL_HISTORY"

# Предметные переменные проекта - последними; их отсутствие не ошибка.
_p_ext="$P_REPO_PROJECT/tools/paths_ext.sh"
[ -f "$_p_ext" ] && . "$_p_ext"

# Sourcing a valid layout succeeds even when no project extension is installed.
return 0
