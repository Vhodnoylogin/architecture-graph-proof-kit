# Tag vocabulary

Tags: инструменты, правила, хранилище

The authoritative shared synonym/sense dictionary is
`infrastructure/admin/tools/tag-senses.json`. Read `semantic-tags.md` before selecting a tag.
Resolve a tentative term with `ledger.py tag resolve "term"`; choose one canonical sense ID.
Definitions distinguish meanings; ambiguous aliases return alternatives rather than the first match.
Broader categories are relations and never automatic synonyms. Preserve existing IDs and entity names.

This table preserves legacy topic-discovery hints. Shared and active-project `knowledge/tags.md`
remain additive for compatibility. Prefixes are topic hints, not synonym definitions; `=` means an
exact hint. Canonical meanings and equivalent aliases belong in the structured dictionary.
Project-specific structured additions use `projects/<id>/knowledge/tag-senses.json`; conflicting
shared sense redefinitions are rejected. Changes to shared vocabulary need direct architecture authority.

Use a separate `Tags:` line in the first 12 Markdown or 14 script lines. Recognized aliases and case
variants are canonicalized. Unknown historical tags are retained and reported. Ambiguous explicit
tags stop a rebuild before replacement, preserving the previous derived index; choose a canonical ID.
If no explicit tags exist, legacy topic hints may infer discovery weights. These are not assertions
that all words grouped under a topic are equivalent. Search and read the exact source before using it.

`ledger.py tags` lists vocabulary; `find` ranks canonical tag coverage (use `--all` for intersection).
New canonical IDs should be concise, stable and unique per meaning; their language is not restricted
to Russian. Do not translate an existing ID or create another ID for an equivalent existing sense.
A genuinely new meaning needs a definition and explicit aliases before routine use.

| Tag ID | Meaning | Legacy topic-discovery stems |
|---|---|---|
| индекс | The project's searchable index and its catalog records. | индекс, index, база, database, csv, snapshot, снимок, fingerprint |
| журнал | A durable journal recording project work and tasks. | журнал, journal, задач, task, доск, =runs |
| отчёт | A report describing work and its results. | отчёт, отчет, report, истори |
| цель | A goal stating purpose, completion criteria and current state. | goal |
| хроника | The dated history of a goal's progress. | хроник |
| сессия | One working session and its journal. | autosave |
| разработка | Software development work, including branches and builds. | разработ, =dev, =git, ветк, branch, worktree, cmake, commit, коммит |
| пути | Filesystem paths and project directory layout. | путь, пути, путей, path, раскладк, layout, junction, переезд, переимен |
| инструменты | Tools and the catalog of tools available to project work. | инструмент, tool, каталог, catalog, тег, =tag, tags |
| правила | Instructions and rules governing project work. | правил, rule, claude.md, памят, memory, промпт, prompt |
| архитектура | The structure and design of the shared project infrastructure. | архитектур, architecture, устройств, развёртк |
| сущность | A durable entity described by one knowledge record. | сущност, entity |
| хранилище | The project's versioned storage, remote copies and recovery facilities. | хранилищ, версион, backup, резервн, restore, восстанов, remote, =store |
| очистка | Cleanup of obsolete material and duplicate records. | очист, чист, clean, dedup, дубл, duplicate, удал, delete, candidates |
| аудит | An audit or verification of project material and behavior. | аудит, audit, check, verify, провер, scan, stats, census, замер |
| токены | Language-model tokens, usage and context budgets. | токен, token, контекст, context, стоимост, cost |
| медиа | Media artifacts and their speech, audio, image and video processing. | медиа, media, speech, реч, audio, аудио, video, видео, кадр |
| облако | The project's cloud execution environment. | облак, облачн, cloud |
