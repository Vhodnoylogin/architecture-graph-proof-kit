# Rehearse and diagnose a managed upgrade

Use the candidate tools in a separate trusted launcher. Keep the original
package, manifest, machine settings, Git refs, both draft layers, untracked
and ignored files, Dolt base/staged/working and session checkpoints.
Follow [workspace staging](../../infrastructure/deploy/knowledge/workspace.md)
with independent copies even if the project already moved. For a version
change run upgrade_rehearsal.py, stage-upgrade preview and apply, deploy,
audit, inspect-links, switch preview and apply. For an unchanged version
use --relocate, stage-relocation and direction relocate. Roll back with the
same ordered roots and receipt, direction rollback and a fresh preview.
Reconcile newer writes before rollback. Retain the old root through readback.

## Before the next prompt

Run from the active journal using its installed tools.

    python infrastructure/deploy/tools/workspace.py --project PROJECT migration-status
    python infrastructure/deploy/tools/workspace.py --project PROJECT --input probe.json migration-status
    python infrastructure/deploy/tools/graph-chat.py admin-context SUBJECT

For one client at a time supply observed fields in a private probe.json,
for example {"cwd":"C:/work/demo","clientProject":"demo","handler":"C:/prior/router.py","trusted":false}.
Use null for a known missing cwd. Omit unknown fields. The handler is the
observed executable Python script path. A different handler may be a wrapper.
Trust is client-reported. These optional inputs diagnose the invocation as
a whole and never update any session. Run without input for roster evidence.
Compare package and handler files with the installed package and audit.
A successful admin-context read does not select a private draft or record
prompt delivery. Normal graph-chat operations inspect the caller directory.

A missing observation can mean no prompt, a failure before the hook,
an untrusted configuration, an old handler or unavailable telemetry.
Check the active root, client trust UI, selected project, actual working
directory, handler arguments and session ID. Inspect journal and product
HEADs and refresh the graph if the source generation is stale. A prompt
attempt supersedes earlier success. An interrupted attempt stays pending.
Pre-tool fallback is distinct from prompt output. Hook output cannot prove
that the client displayed or the model used the data.

## Existing Desktop threads

Reopen the active root, inspect trusted hooks and resume the original
thread there if supported. Send a read-only prompt asking it to identify
the automatically supplied subject, generation and journal SHA before
running any command. Compare the answer, the prompt event and the roster.
Do not rely on project reassignment alone. Same-ID recovery was tested
with synthetic hooks, not by moving a live Desktop conversation.

If the client retains the old cwd, checkpoint outstanding work on the
original route first. Keep its session ID for session-status and recovery.
Record a handoff in the journal with the assignment, pending changes,
evidence and product pins. Open a new chat in the active root. Verify cwd
and trust. Prepare a private JSON file with previous (old session digest),
replacement (new raw ID) and activation (current migration-status UUID).

    python infrastructure/deploy/tools/workspace.py --project PROJECT --input handoff.json replace-client
    python infrastructure/deploy/tools/workspace.py --project PROJECT --input handoff.json --apply replace-client

Compare the subject and digest before apply. The new epoch requires fresh
prompt output from all clients. Read back the handoff in the new chat.
The operation only changes the expected roster, never transfers a worktree,
conversation or privileges. To reverse it repeat with the current epoch,
new digest and original ID. Do not edit client storage.

## Supervision and provenance

    python infrastructure/deploy/tools/architecture-supervisor.py observations --journal ROOT --project PROJECT

Append --target ID --action suspend for a preview and then --apply TOKEN.
Use resume the same way. Check availability and outstanding work independently.
An absent disk alone never initiates suspension. The operation retains
target protection, events, incidents and observation history. An unmatched
prompt in the same journal or an unfinished worker step prevents suspension.
Inspect outstanding turns before retrying. This is a conservative local
check and cannot detect unreported processes.

Inspect coverage for absent roots, skipped entries and errors. A partial
report is unsuitable for cutover. Use quiet local trees. Metadata readback
cannot rule out hostile races. Leave immutable archives under their own
manager outside writable roots. Do not split shared files automatically.
The offline snapshot reads standard Git line-ending settings and reconstructs
ordinary LFS pointers locally. Custom filters, nonstandard profiles and local
LFS process overrides require separate reconciliation on a copy.

Use --archive JOURNAL FULL_COMMIT during rehearsal for historical references.
An index hint cannot verify bytes. An absent blob at the selected revision
does not prove deletion across every archive. Recover only from evidence
with independently checked provenance and hashes.
