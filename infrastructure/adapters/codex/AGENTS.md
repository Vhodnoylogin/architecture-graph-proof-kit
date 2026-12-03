# Codex adapter for the common map

Read `AI.md` first. **Чат-проект** means a group of sessions united by one project.
Resolve the active journal from `../local/paths.json` and `projects/<id>`; do not read foreign journals.
Read `projects/<id>/AI.md`, with the legacy `CLAUDE.md` fallback.

Codex-specific knowledge: `infrastructure/deploy/knowledge/codex.md`.
Map, skills and optional hook installation: `infrastructure/deploy/tools/codex_harness.py`.
New hooks require client trust verification; a configuration file does not prove they executed.
Until hooks are connected, record results in the journal and use
`infrastructure/deploy/tools/save.py` after completed owner-assigned work.
Existing project migration is a separate task. Internal reports and curated knowledge use English;
communicate with the owner in their language and preserve entity names and original evidence.
