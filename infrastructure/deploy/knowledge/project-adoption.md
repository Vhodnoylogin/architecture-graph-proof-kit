# Adopt AGPK in a project

An Architecture Graph & Proof Kit release is a ZIP built from one source commit and
identified by SHA-256. The installer lives in the `architecture-graph-proof-kit` source
checkout or the verified ZIP.
Use a release qualified by the complete local release profile. Keep the archive, the
qualification report and the other archives required by the journal's history.
Use the package with a local journal store and local tools.

## Start a new journal

Use a primary local Git checkout on main for the journals. When the storage main already
has the intended architecture pin, proceed directly to the installer. For a new empty
store, initialize it in its own directory, create the first commit and select the release
with the package tool. Set the PowerShell variables to absolute paths. The release pin is
the package object from the full release report.

~~~powershell
$tools = Join-Path $source 'infrastructure/deploy/tools'
git init --initial-branch=main $journalStore
git -C $journalStore commit --allow-empty -m 'Initialize journal storage'
python "$tools/package_runtime.py" convert --repo $journalStore --release-dir $releaseDir --architecture $pinFile
git -C $journalStore diff --cached
git -C $journalStore commit -m 'Pin the architecture for new journals'

python "$tools/init-project.py" --journal-store $journalStore --release-dir $releaseDir --root $sessionRoot --id $projectId --adapter codex --formal-tools install
~~~

Stop at the first failed command. Use a separate session root. When the project ID is new,
the installer creates the project branch, map, direct Dolt database and initial checkpoint.
When the ID already exists, it attaches to the chosen journal and restores its exact
database revision. With a [configured journal origin](local-package.md#journal-synchronization),
the installer reads the store without publishing. For offline provisioning, use a local
store with the required history and stage the pinned Dolt executable and Z3
interpreter in the environment before running the installer. Review the generated project
map and choose the product repositories and acceptance procedures.

## Update or migrate a journal

Take a consistent backup of the current Git and Dolt pair, local configuration and
uncommitted work. Record any rows beyond the last published checkpoint. Rehearse in a
separate primary checkout and session with a disposable local bare origin. Use [local
package rollout](local-package.md) for the precise commands.

- A package-backed journal takes an explicit pin update with package_runtime.py update.
  Start with the [automated rehearsal](local-package.md#select-a-later-release)
  for a direct Dolt journal. The update command stages the common lock in a clean
  checkout without an installed projection.
  Existing project branches each retain their own choice of release.
- A journal with embedded tools uses package_runtime.py convert. Convert its storage main
  and the intended project branch independently. Package project-owned executable files
  from the exact migration commit when present.
- Earlier SQLite or Dolt projection storage first follows the [database rollout
  procedure](existing-project-rollout.md) on a copy, with a data comparison. Preserve the
  approved business schema, stable IDs and the recovery path for historical checkpoints.

## Accept each project independently

A qualified toolkit release verifies the common implementation. Each project's rollout
needs its own evidence for its actual repositories, data and environment.

1. Identify the source Git and Dolt revisions, native schema or migration mapping,
   product checkout roots, adapter and expected cross-product dependencies. Record the
   backup and restore procedure.
2. Restore the migrated pair into clean roots in both formal modes. Use
   formal-verify.py --commit HEAD --strict --mode auto for an authored claim. Use
   --shared for common solver health in a fresh journal without authored claims.
   Confirm off reports disabled while the same saved evidence remains available.
   Compare typed rows, keys, history, views and graph relationships. Check the Git source
   refs stayed stable during attachment. Rehearse recovery of the original pair.
3. Run context.py pack, review that the project map and mandatory rules are present,
   then check subject entry points. If the workflow depends on a live desktop adapter,
   observe its entry and hooks in an isolated session. Audit installed product Git hooks
   on each clone used for development.
4. Exercise one small owner-approved end-to-end change on a product copy. Follow
   [product controls](product-controls.md) with workflow 2. Run start, prove a plan
   and its negative control, stage the source graph, run implementation tests on the
   exact commit and review an applicable product scenario. Run finish, save locally and
   use `product-gate.py verify` on the final commit. Check an ordinary local commit without
   a plan and refusal of an explicit implementation check without its source graph. In a
   disposable local repository, check that a draft on `develop` under the default policy
   produces no release claim and the same draft on `main` or a tag fails before the journal
   checkpoint. If using a graph-only snapshot, confirm the verified implementation is its
   direct parent. A known consumer should see the
   replacement in start while remaining pinned to its previous version.
5. Retain the release and Git/Dolt pins, evidence, applicable limitations and recovery
   procedure. Remove disposable worktrees and data copies after verification. Perform
   a real cutover after project-specific acceptance, when the current state still
   matches the tested input and the project is ready for a single-writer window.

One journal coordinates the products using it through its own Dolt graph. Each product
repository holds its own development graph fragments. If products in different journals
depend on each other, use the versioned capability and use exports and portfolio impact
command from [the dependency graph guide](../../admin/knowledge/dependency-graph.md).
