# AI-сессии: контекст, знания и продолжение работы

Tags: сущность, токены, правила

Shared rules do not depend on the AI client. Configuration paths, map import syntax, hook events,
journal formats and available models belong to the environment adapter. Adapters are documented in
`infrastructure/deploy/knowledge/claude-code.md` and `infrastructure/deploy/knowledge/codex.md`;
historical Claude measurements do not apply to Codex.

## Context

Find existing knowledge in the catalogue first, then read the required section. Read large source files
when changing them, using line ranges. Keep the task, state and next step in a short goal file;
keep history separately. This supports work within bounded context regardless of client implementation.

Do not assume without verification that every AI client reloads edited maps, sends the entire history
on every request, automatically runs hooks or retains the same message composition. The adapter must
describe this behavior and its verification explicitly. Cost estimates require actual metrics for the
selected environment, model, cache and measurement period.

## Continuing on another machine

Transfer work state: the goal, owner decisions, verified knowledge, reports, tools and chat correspondence.
The client conversation may remain on the previous machine. At startup, pull changes and read the goal
and inbox. After replying, record changes and save; successful local saving and successful delivery
are separate states.

Sources: `AI.md`, `infrastructure/deploy/tools/save.py`, `infrastructure/admin/tools/ledger.py`;
recovery verification: `python infrastructure/admin/tools/selftest.py`.

## Client adapter

The adapter loads the map, translates response-start/end events, reads the client journal into the
shared format and identifies the current project and chat. The shared toolkit provides storage, search,
asynchronous messaging and program calls. Its CLI can be called manually when the client has no hooks.

For a new client, verify these four boundaries in a test session first. Build the adapter against a
confirmed format rather than renaming fields from another client's journal.

## Record language

English is the primary language for knowledge records and internal agent reports, including
reports passed between chats. Reports default to English unless the owner explicitly requests a
human-facing report or another language. A requested human-facing report follows the owner's
language unless otherwise specified. New curated knowledge and work summaries use English by default. Compared with Russian,
English has fewer inflectional word-form variations, making lexical search and normalization easier.
Preserve entity names and necessary source-language quotes, transcripts and evidence. Owner-facing replies follow the owner's language. The required
policy, including historical records and tag identifiers, is in `architecture.md` → Record language.
