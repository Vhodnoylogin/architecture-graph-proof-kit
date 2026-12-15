# Local AGPK packages

Tags: architecture, deployment, storage, verification

The `architecture-graph-proof-kit` source repository owns the common tools, rules,
client adapters and migrations.
Build immutable releases from its `main`. Keep the archives in a local release directory backed
up with the journal. Use a separate package for project-owned tools when a journal carries
subject-specific code. Product repositories continue to version their own code and development
graphs. Each chat-project journal versions its own knowledge, evidence, requirements and
coordinating graph. Git stores journal files and checkpoints. Dolt stores structured records,
history and the graph across products. Run calculations and verification locally.

A package-backed journal's root `architecture-lock.json` identifies the exact common source
commit and ZIP SHA-256. A journal whose tools are packaged also has
`projects/<id>/index/extension-lock.json`. AGPK declares its name in the archived
[package metadata](../package-metadata.json). The archive name is its SHA-256 followed by
`.zip`. Existing pins still select their original archives, including releases without the metadata.
The installer checks the archive, the pinned source identity and each file's digest. It lays out
the verified tools at their normal paths in the local worktree, where Git ignores them. This
keeps existing launcher paths and adapters usable while the tracked journal holds data and locks.
The journal keeps its Git attributes and ignore rules. A fresh installation needs the archives
for the selected snapshot. Retain old archives for as long as their snapshots must be recoverable.

## Build a release

Use the [architecture development workflow](architecture-development.md) to qualify the exact
candidate locally before moving it to `main`. Keep the release directory and pin output files
outside both source and journal worktrees. Use `result.json` from the full qualified run as the
authority for the released ZIP and its pin. Save the value of its `package` field as
`$architecturePinFile`. The `build` subcommand also works for candidate fixtures and historical
reproduction. Its pin describes archive identity.

```powershell
$qualification = Get-Content -Raw -LiteralPath $releaseReport | ConvertFrom-Json
if (-not $qualification.qualified) { throw 'Full local release qualification is required' }
$qualification.package | ConvertTo-Json | Set-Content -LiteralPath $architecturePinFile -Encoding utf8NoBOM
```

For an existing project that has its own tools, build the extension from the exact Git commit
that will be converted. Set `$legacy` to the source journal checkout, `$projectId` to the
current ID, and `$legacyCommit` to the recorded source SHA. The extension includes project tool
and adapter files and recognized source files under its index. The data contracts and indexes
stay in the journal.

```powershell
$packageTool = Join-Path $source 'infrastructure/deploy/tools/package_runtime.py'
$extensionPin = python $packageTool build --repo $legacy --revision $legacyCommit --project $projectId --release-dir $releaseDir
if ($LASTEXITCODE) { throw 'Project extension build failed' }
$extensionPin | Set-Content -LiteralPath $extensionPinFile -Encoding utf8NoBOM
```

## Convert a journal on a copy

Preserve the starting Git SHA, Dolt revision and transport ref. Back up local settings, pending
journal files and the database with a consistent snapshot. Keep the original running checkout
available for rollback. Use an isolated primary checkout of the journal repository with a clean
index and worktree. Convert the storage `main` on its own checkout branch, then each selected
`projects/<id>` branch on its own exact starting revision. A journal on an older directory
layout first follows [layout transition](layout-transition.md).

Set `$storageMain` to the isolated storage checkout on `main` and `$projectCopy` to the
isolated project checkout on `projects/<id>`. Run each conversion only for its intended checkout.

```powershell
python $packageTool convert --repo $storageMain --release-dir $releaseDir --architecture $architecturePinFile
if ($LASTEXITCODE) { throw 'Storage main conversion failed' }
git -C $storageMain diff --cached --stat

python $packageTool convert --repo $projectCopy --release-dir $releaseDir --architecture $architecturePinFile --project $projectId --extension $extensionPinFile
if ($LASTEXITCODE) { throw 'Project conversion failed' }
git -C $projectCopy diff --cached --stat
```

Omit `--extension` for a project without packaged subject tools. Inspect the full staged
diff and verify that only the selected package files, ignore rules and locks change. Keep
the journal map, stable IDs, requirements, history, evidence, native data contract and exact
Dolt checkpoint. Commit the reviewed migration in the isolated repository. Keep Git ancestry
and Dolt history. Transfer the candidate and exact Dolt checkpoint to a disposable local file
origin before cold recovery. Keep its previously available checkpoints for historic recovery.

## Restore and use the exact snapshot

Run the installer from a verified architecture source checkout or from the trusted architecture
archive extracted outside the journal repository. Before running an extracted launcher, compare
the archive SHA-256 with the trusted lock. Use a primary journal checkout in `$journalStore`
that selects the intended project branch from a [checked origin](#journal-synchronization).
For recovery without a local database the origin must hold the project's Dolt transport
ref. Set `$root` to a separate, empty
session directory. The same release directory must provide the archive for every lock in the
selected journal snapshot.

```powershell
$init = Join-Path $source 'infrastructure/deploy/tools/init-project.py'
python $init --journal-store $journalStore --release-dir $releaseDir --root $root --id $projectId --adapter codex --formal-tools off
```

For a second fresh root, choose `--formal-tools install` to enable local proof replay. Use an
already provisioned pinned Z3 runtime or stage the required dependencies before testing offline.
An explicit installation failure returns a failure code and leaves the recovered workspace
available for retry.
To start with an empty storage repository, follow [the adoption guide](project-adoption.md).
Current archives carry the default storage attributes. Conversion seeds them in a storage
main without an attributes file and preserves an existing file.
If an archive is missing or altered, recover the exact file before retrying. The installer
selects the lock files, data contract and Dolt checkpoint from the same Git revision. For an
older snapshot whose tools are embedded in Git, use its [original deployment procedure](project-deployment.md).

Before adopting a converted snapshot, compare the journal Git SHA, Dolt HEAD and original
checkpoint. Compare typed rows, views and graph relationships, then exercise the product's
working entry points and a local save. With proofs enabled, use the restored tools to replay
the saved claims using `formal-verify.py --commit HEAD --strict --mode auto`. Its receipt
includes both the journal commit and architecture package identity. With proofs off, confirm
`disabled` and access to the same stored data and evidence. During read-only restoration,
confirm the source refs and stored checkpoint are stable. Keep the evidence locally.

## Journal synchronization

`save.py "<message>"` and `save.py "<message>" --local-only` save the package-backed
journal and checkpoint Dolt locally. They work offline. Installation can read a configured
`origin` and leaves publication to a separate command. A new store can start without a remote.
The optional Codex `--hooks` setting keeps package-backed journals offline. Session start
and prompt submission stay silent, and Stop saves locally. Adding `--push` to the hook
configuration enables `save.py --pull` on start and prompt submission and synchronization on Stop.

To synchronize, configure one `origin` for both Git and Dolt. Use one fetch URL. An explicit
`pushurl` and both effective Git URLs must match it byte for byte. Check URL rewrite rules.
Supported forms include an absolute local path, a hostless `file://` URL, HTTPS without
userinfo, `ssh://[user@]host[:port]/path` and `git@host:team/repo.git`. Keep passwords,
query strings and fragments out of URLs. Use the host's credential setup. The selected
protocol must be allowed by any inherited `GIT_ALLOW_PROTOCOL`.

Start with an initial branch and commit. Check access to the project branch, the custom
`refs/dolt/projects/<id>` ref and the reserved `refs/tags/project-genesis/<id>` tag.
An ordinary Git push alone cannot establish support for these refs. Keep the selected
release and its pin available on each machine. An existing Dolt origin must already
match the selected Git destination and project ref. A mismatch stops synchronization
and leaves the Dolt origin intact.

Package-backed synchronization covers `projects/<id>` and its Dolt checkpoint. Session
branch cleanup and promotion to `main` are outside this operation.

- Use `save.py --pull` to receive the journal and check its Dolt checkpoint.
- Use `save.py "<message>" --push` to save locally first and then synchronize. For an
  existing checkpoint or a retry, use `save.py --push`. Run pull and push separately.
- Check `local/save-local-state.json` for the local save and `local/save-state.json` for
  the push. A missing or invalid origin can leave a successful local save with synchronization
  still unconfirmed. Check the failure reason and follow the [Git/Dolt recovery procedure](dolt-storage.md#two-pc-synchronization-and-recovery)
  before retrying. Product repository pushes are independent.

## Select a later release

For a running packaged journal with direct Dolt, rehearse the committed checkpoint
in a new private directory. Use trusted packages and a short output path. Supply
the current and candidate ZIPs in the release directory. The optional archive
parameters resolve historical references against one exact earlier journal.

```powershell
python infrastructure/deploy/tools/upgrade_rehearsal.py --repo $journal --project $id --architecture $newPin --release-dir $releases --output $trial --archive $oldJournal $oldCommit
```

The tool makes a local database backup, recovers three independent checkouts and
runs the installed graph readers in each. Only the core lock changes in the
candidate. The project extension stays pinned. The comparison covers the native
and federated graphs, visible groups, product revisions and evidence origins.
The rollback checkout must reproduce the original commit and generation.
For older packages that lack a journal projection, the comparison reconstructs
that layer from each pinned Git tree. Check journalIntegrated on the candidate
stage and review the journal digest and issue count alongside the native graph.
The trial rejects loss of existing journal support and keeps the old active view.
Historical and missing references appear in the receipt as diagnostics.

Check `receipt.json` for the three results and any drift from the published
generation. If the input changes while rehearsing, keep both drafts and repeat
on the new checkpoint. The trial contains private Git draft bytes under
`drafts/` and local bindings. Its scope is the committed Git/Dolt pair. The separate draft check
restores the local database backup under drafts/native-replay with a private
configuration and compares the committed revision, staged root and working root
to the source. A mismatched root fails the trial. See doltDraftReplay.position.

For ordinary pending Git paths, inspect gitDraftReplay. A verified result means
an independent checkout of the original commit reproduced the complete staged
entry list and the captured working changes, including untracked and deleted
files. The private copy lives under drafts/replay. A manual result flags links
or unresolved index stages. Empty means no pending Git paths. Git replay excludes ignored files, index flags and client settings.
The combined draftRestoreVerified flag covers the captured Git paths and native
roots only. It stays false when Git replay needs manual attention. A positive result
does not authorize activation or claim migration of edits to a changed schema.
Keep the original session and a complete backup of all pending work, ignored
files and local settings. Check client trust, routing and pending work separately.
An explicit rollout still needs the project's [adoption checks](project-adoption.md).
The rehearsal has no live switch or publication step.
For a managed workspace, continue with [staging, switch and rollback](workspace.md#upgrade-relocation-and-rollback).

Run `package_runtime.py update --repo
<clean-copy> --release-dir <directory> --architecture <new-pin.json> --project <id>`.
Omit `--project` to select the default on storage `main`. Keep both releases available.
An upgrade is complete after the new pair recovers in a separate root and matches the actual
working state. If recovery fails, resume from the retained original root and exact pair.
