# Architecture administration

`admin` contains shared knowledge about the structure of чат-проект groups and tools for working with their architecture.

- `knowledge/chat-project-storage.md` — entities, boundaries, branches and knowledge organization.
- `knowledge/ai-sessions.md`, `knowledge/tags.md` — shared session rules and vocabulary.
- `knowledge/async-chats.md` — tasks, acceptance, linked replies and delivery boundaries.
- `knowledge/external-tools.md` — programs, speech, audio/video and turning results into knowledge.
- `knowledge/subagents.md`, `agents/` — roles, economical delegation and task cards.
- `knowledge/decisions-and-context.md` — decision states, task context and freshness verification.
- `tools/ledger.py`, `tools/schema.py` — journal, decisions, chat mail and administrative schema migrations.
- `tools/catalog.py`, `tools/search_engine.py` — scoped multichannel discovery; `knowledge/knowledge-search.md` defines scope and evidence selection.
- `tools/context.py` — bounded context packets and source-based knowledge attestations.
- `tools/external.py`, `tools/external-profiles.json` — external program calls and portable profiles.
- `tools/mailbox.py` — explicit packet delivery between projects without reading foreign journals.
- `tools/media.py`, `tools/windows-speech.ps1` — finite media jobs, speech and knowledge drafts.
- `tools/context_benchmark.py`, `knowledge/capabilities.md` — measured usage, quality and new capabilities.
- `tools/retrieval_eval.py` — labelled retrieval/character experiment without model calls.
- `tools/selftest.py`, `tools/tests/` — shared-toolkit checks.

Deployment and synchronization belong to `deploy`. Legacy command shims in `tools` preserve compatibility
and contain no second implementation. The read-boundary adapter is `infrastructure/deploy/tools/hooks/claude_guard.py`;
the shared principle is described in ai-sessions. The journal analyzer is `infrastructure/deploy/tools/claude_tokens.py`.
Repository branch management belongs to `projects/repo-admin/tools/branches.py`, a repo-admin project tool.

Extensions for the active project: [project-extensions.md](knowledge/project-extensions.md).
