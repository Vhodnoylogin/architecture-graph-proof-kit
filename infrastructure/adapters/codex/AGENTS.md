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
the selected workspace. Read, diagnose, edit, test and save local Git checkpoints using
normal client permissions while the plan or proof is in progress.

For a direct request to save and stop, run `AGPK ["session-save-stop"]` and finish the
turn with the checkpoint status. On a later continuation read `AGPK ["session-status"]`
and resume the same private worktrees, including their index and pending files. Use
`AGPK ["session-restore"]` to extract verified backup bytes into a separate directory.
Consult the project graph through `AGPK ["graph-products"]` and `AGPK ["graph-origin", node]`.
Use `AGPK ["graph-structure-path", source, target]` for a route through physical sources
and `AGPK ["graph-path", source, target, relation]` for a directed subject dependency.
Before development, use the product graph overview delivered with the prompt and inspect the
relevant facts. Run `AGPK ["graph-context", productId]` if the overview was missing or you need
to select a product or refresh your view. Ordinary work remains available.
After work, record the outcome with `AGPK ["graph-result", featureOrProductId, productCommit, factualSummary]`.
Save the reviewed graph with the local journal workflow and repeat the same result request
to confirm it was saved. `AGPK ["graph-activity"]` lists observations for the current chat.

Codex-specific knowledge: `infrastructure/deploy/knowledge/codex.md`.
Map, skills and optional hook installation: `infrastructure/deploy/tools/codex_harness.py`.
New hooks require client trust verification; a configuration file does not prove they executed.
Until hooks are connected, record results in the journal and use
`infrastructure/deploy/tools/save.py` after completed owner-assigned work.
Existing project migration is a separate task. Internal reports and curated knowledge use English;
communicate with the owner in their language and preserve entity names and original evidence.
