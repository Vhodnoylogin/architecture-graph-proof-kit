# Codex adapter for the common map

Read `AI.md` first. **Чат-проект** means a group of sessions united by one project.
Resolve the active journal from `../local/paths.json` and `projects/<id>`; do not read foreign journals.
Read `projects/<id>/AI.md`, with the legacy `CLAUDE.md` fallback.

The primary model interprets the owner's task in this chat, prepares the plan and task
instructions, delegates scoped work and decides what the checked results support. Local
researchers, developers and critics return work and findings to this chat. Scripts run
the named checks and record the exact inputs and results.

Use `AGPK ["enrolled-products"]` and the
[verification workflow](../../deploy/knowledge/cycle-supervisor.md#before-the-first-source-edit)
to find the checkout, prepare the plan and check the evidence. For W2 use `task-w2` on
the selected workspace. For managed W3/W4 source changes, use workspace.py preflight
before editing, including internal refactors and drafts. Prepare missing requirements
and models proactively. Keep reads, diagnostics, test preparation and local Git checkpoints
available. Follow the recorded missing-tool route only for a genuinely absent tool.

For a direct request to save and stop, run `AGPK ["session-save-stop"]` and finish the
turn with the checkpoint status. On a later continuation read `AGPK ["session-status"]`
and resume the same private worktrees, including their index and pending files. Use
`AGPK ["session-restore"]` to extract verified backup bytes into a separate directory.
For a configured [managed workspace](../../deploy/knowledge/workspace.md), start substantive work
with workspace.py start, plan missing steps, register artifacts and finish with end and receipt readback.
Inspect an existing result without a code-change plan. Report any retained drafts or pending steps.

Before development read the prompt overview and each affected graph. From the journal use
`python infrastructure/deploy/tools/graph-chat.py graph-context PRODUCT` and `graph-origin ID`.
The direct CLI returns JSON on success. The legacy AGPK array is a hook transport and its
shell interception message alone does not indicate that a graph operation failed.
For cross-product requests, store a resumable assignment in the journal, link all affected
products, and check the verified incoming journalLinks from each of their contexts.
Record each product's factual outcome via `graph-result FEATURE COMMIT SUMMARY`. After a local
save repeat the request, refresh with `graph-refresh`, confirm the current generation from
each consumer and inspect `graph-activity`. Preserve unrelated files and the index.

Codex-specific knowledge: `infrastructure/deploy/knowledge/codex.md`.
Map, skills and optional hook installation: `infrastructure/deploy/tools/codex_harness.py`.
New hooks require client trust verification; a configuration file does not prove they executed.
Until hooks are connected, record results in the journal and use
`infrastructure/deploy/tools/save.py` after completed owner-assigned work.
Existing project migration is a separate task. Internal reports and curated knowledge use English;
communicate with the owner in their language and preserve entity names and original evidence.

## Test design in the main workflow

During requirement analysis, derive typical inputs and boundaries. Include tests
in the main assignment. Each test must be atomic and cover one observable property.
Define its expected result and counterexample before code. Delegate to a fresh
writer and have the critic check independence and diagnostic precision.
Return evidence to the same assignment. See the workspace guide in
infrastructure/deploy/knowledge/workspace.md for the tests field.
