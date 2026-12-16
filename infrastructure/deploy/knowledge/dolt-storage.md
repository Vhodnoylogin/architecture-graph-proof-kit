# Dolt-backed storage for a чат-проект

Each new project has its own versioned Dolt journal and uses the native working store
from its first deployment, both on a PC and in Claude Code cloud. The storage descriptor
records `"backend": "dolt"` and `"workingStore": "dolt"`. Existing projects keep the
storage recorded in their Git branch until a verified per-project activation.

## Paths and the source of each record

| Path or ref | Contents |
| --- | --- |
| `local/dolt/projects/<id>/repository/` | Local native Dolt clone and staged or committed project changes. |
| `projects/<id>/index/db-storage.json` | Versioned storage type, in the project checkout. |
| `projects/<id>/index/dolt-head.json` | Exact Dolt commit referenced by the project Git snapshot. |
| `refs/dolt/projects/<id>` | One custom Git remote ref for that project's Dolt objects. |

The native working set serves reads and writes. `save.py "summary"` makes a Dolt commit
from those changes. Catalogue and search derive from the scoped files.
For direct projects, `ledger.py sql` provides read-only Dolt queries. Use `find`, `tool`, `tags` and
`search` for derived catalogue information, and the journal commands for author edits.

Dolt versions rows of `journal`, `tasks`, `runs`, `chats`, `decisions`, `decision_events`,
`messages` and `message_reads`. It stores their IDs as exact 64-bit integers and the text columns
with case-sensitive, no-pad collation. Local chat activity is stored in
`local/dolt/projects/<id>/chat-activity.json`. The project publishes its author rows through
the native backend and keeps the journal, knowledge files and models in its Git branch.

Direct Dolt projects can add the [dependency graph](../../admin/knowledge/dependency-graph.md).
The two graph tables join the same native history at the first saved graph edit. Older checkpoints
retain their existing schema. Save and synchronization validate the merged graph before publication.

### Restore from a shallow local mirror

Fetch both `refs/heads/projects/<id>` and `refs/dolt/projects/<id>` under their
original names. A depth of one on both refs suffices when the native tree still
contains the requested checkpoint. A normal single-branch clone omits the second ref.
During clone and fetch AGPK reads the local shallow transport into temporary storage,
checks the tree ID and serves that tree from a parentless Git commit to Dolt.
The temporary commit has no authority over the pin. The journal selects the exact
Dolt revision. The mirror, its shallow boundaries and the configured origin stay intact.
Allow space for one additional copy of the transport tree during this operation.
If the checkpoint is absent, recover the matching native ref from another backup.
Keep full archives for Git history, ancestry checks and publication.

### Project-owned tables

A direct Dolt project can keep additional tables and views in the same database and history.
The project owns `projects/<id>/index/db-native.json`. Keep that regular Git file and
`dolt-head.json` in the same project snapshot. The data itself travels through the project's
native Dolt ref. The shared installer reads both pins from the selected snapshot, checks the
project identity, physical schema, graph and declared data constraints, and installs a new
local clone only after validation. This works with formal verification enabled or disabled.

Version 1 of the manifest has ordered `tables` and `views` arrays and a required
`definitionsSha256` fingerprint for attachment. Each table names its columns with type and
nullability, its primary key, and optional unique keys and an auto-increment column. Supported
types are `bigint`, `text` and `varchar(n)` for 1 through 768. Each view has a name and a
single SELECT query. Optional named `checks` use a SELECT that returns rows only when a data
constraint is violated. A constraint failure blocks installation and publication. Shared
table names are reserved. Changes to a committed subject schema require a separate schema
transition and a corresponding checkpoint.

Use `init-project.py --id <id> --adapter codex` or the existing Claude deployment entry.
The deployer installs the pinned executable on Windows and Linux amd64 in the shared host toolchain cache. Previously installed executables in `local/dolt/runtime/` are still usable. Each project keeps its own Dolt database and configuration.
The manual installer is `python infrastructure/deploy/tools/dolt-install.py`. Use
`--archive /absolute/path/to/pinned-release-asset` for an offline install. It verifies both the
archive and the executable. [Official pinned release](https://github.com/dolthub/dolt/releases/tag/v2.7.7)

## Two-PC synchronization and recovery

Run `init-project.py --id <id>` from a new PC to attach an existing project. The installer
reads the published `projects/<id>` branch and restores the exact Dolt commit named in its
checkpoint, even if the Dolt ref also contains a newer revision. The installation needs
read access to Git and the Dolt ref. For a package-backed journal, use the same
[checked origin](local-package.md#journal-synchronization) for both. Installation leaves
the remote project unchanged. To receive later changes, run `save.py --pull`. The
package-backed workflow checks the incoming Dolt checkpoint before merging the Git branch.

Run `save.py "summary" --local-only` for a local checkpoint with no network access.
Package-backed journals also save locally by default. With `save.py "summary" --push`,
they save the local checkpoint first. Before publishing the Git branch, the tool merges
author rows using Dolt, sends a branch named for the immutable Dolt revision and fetches it back
to verify the hash. The Git commit points to this verified checkpoint. After a push, the
package-backed workflow reads the remote branch again, even when Git returns success.
It confirms the attempted commit is the tip or an ancestor and fetches that commit's exact
Dolt checkpoint. Check `local/save-state.json` for the synchronization outcome.

A Dolt upload followed by a rejected Git push leaves
the upload available for retry while fresh machines keep restoring the last Git-published checkpoint.
For the first publication of a new ID, the tool reserves the exact Git commit via
`refs/tags/project-genesis/<id>` before uploading its Dolt checkpoint. It then creates
`refs/heads/projects/<id>` at the reserved commit. Keep the reservation and checkpoint history
available. Ordinary project updates should preserve that history.

If the reservation exists and the project branch is still absent, rerun `save.py --push`
from the original checkout. Use the exact Git commit at the reservation and the native revision
recorded in its pin if a recovery checkout is needed. When the original checkout is lost after
the native upload, fetch the reservation and recover its exact project commit and Dolt checkpoint
in an isolated checkout before resuming publication. If the checkpoint is unavailable, recover it
from a verified copy of the originating Dolt history. Keep the reservation in place while
recovering the checked inputs.

If a published Dolt project has no checkpoint in the selected checkout, a fresh deployment stops.
Recover the project commit with its checkpoint and then retry deployment.
Run `save.py --push` without a message to deliver existing checkpoints. Disjoint local edits stay
in the active working store until you save them with a message. Direct Dolt receive requires a
clean working set before merging a newer remote revision. Save pending edits with a message and
retry synchronization. If Git has advanced to the newer pin, author commands wait for that sync.
A conflicted merge retains the local checkpoint, incoming revision and
recovery record.
An ordinary `git clone` obtains journal files and the pointer. Deployment obtains the separate
Dolt ref from the same remote. [Dolt Git transport](https://www.dolthub.com/docs/sql-reference/version-control/remotes/#git-remotes)

Independent row changes are merged by Dolt. Conflicting cells or invalid combined decision histories
stop publication. The local revision, the incoming revision and the pending merge record under
`local/dolt/projects/<id>/` retain the information needed to recover. Pause writers and inspect the
native revisions and the pending record. Resolve the merge in the local Dolt `working` branch and
commit the resolution with both parents. Then rerun `save.py --push` to validate and publish the
verified checkpoint. Git transport may require its own credentials or permissions to access custom refs, particularly in a managed cloud environment.
[Dolt conflicts](https://www.dolthub.com/docs/concepts/dolt/git/conflicts/)

## Existing projects

For the temporary transition of a deployed project, use the separate
[migration runbook](existing-project-rollout.md).

## Formal verification on different PCs

The per-machine `formalVerification` setting controls whether that machine runs a solver.
Both machines share the same Dolt data history, Git knowledge and model files. A formal receipt
identifies its run mode, status, claim, input fingerprints and checked Git revision. A run in
off mode has the outcome `disabled`. It creates no proof. For shared evidence, cite the exact
verified revision and inputs in the existing knowledge or decision reference. A fresh proof of
changed inputs needs a new check and receipt. If relevant inputs include database rows, cite the
exact Dolt revision and provide a reviewed formal model of those rows. The solver verifies its
stated model. [Formal verification](formal-verification.md)
