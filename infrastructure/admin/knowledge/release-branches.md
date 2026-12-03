# Product sources, releases and development branches

Tags: репозитории, сохранение, архитектура

## Owner's default across chats and developments

On 31 October 2026 the owner made the following repository arrangement a default
for all chats and developments, not only Skyrim mods: released work in `main`
and one active branch for subsequent development. The direct instruction was
"это должен быть стандарт для всего. Включая другие чаты и другие разработки."
It referred to the proposed arrangement "Приведу репозиторий к схеме main для
выпущенного содержимого и одна ветка для дальнейшей разработки."
Source: CLAW chat `01a10329-e504-75a0-8b3a-84809ee1844d`; selected assistant
message `msg_042563fdc48d2147016ae5e2e92e1881918342eeee2d931a0e`.

The owner subsequently clarified the source/output layout by analogy with a
Java/Maven module: "Таргет не идет в гит. Только сорсы." This supersedes the
earlier `main/test/` folder convention. The analogy defines source and build
boundaries; it does not require Java or Java-specific directory names.
The final explicit request was to formulate repository/release rules, make them
shared knowledge and give the canonical rule to the existing Morphbench chat
so that it can align its own repository. That handoff is authorized; editing
another product's repository or foreign journal is not implied.

## Repository and source ownership

- Give an independently maintained product its own repository. A host tool and
  an independently released plugin are separate products: plugin source does
  not become a permanent subtree of an unrelated mod repository or the host.
- Share implementation through an explicit dependency pinned to a known version
  or commit, using an appropriate package manifest, fetched source or submodule.
  Do not maintain silent copied forks of the same calculation code in several
  products. Declare the canonical owner, version and build dependency; preserve
  licences and provenance. A release's corresponding-source package may contain
  dependency source required by its licence, but that generated package remains
  a release asset rather than a second maintained source tree.

Apply the following layout to the product repositories being worked on:

- Use `src/main/` for production source and authored resources and `src/test/`
  for unit/integration test code, reusable test actors/scenes, presets, fixtures
  and their instructions. Both kinds of tests share that hierarchy; do not keep
  a second `test` or `tests` root. Use appropriate language/module subdivisions
  and `resources/` within the common hierarchy.
- A required authored binary resource may be source when it is an authoritative
  input rather than reproducible build output. Keep it within that resource
  hierarchy and record its origin, author/version or source hash, applicable
  licence and role. Being binary alone does not justify a root-level store.
  Generated NIF/TRI or image variants belong to output when scripts can recreate
  them from the maintained inputs; maintain those scripts and inputs instead.
- Put generated build trees, DLLs, compiled plugins, copied release payloads,
  packages, generated source archives, reports and other reproducible output
  under ignored `target/`, or an explicitly configured external build location.
  Track only maintained source and source resources. Generated DLL/PEX/ESP/ZIP
  files are not source and must not be committed, including through Git LFS.
  Publish downloadable builds as release assets, separate from the source tree.
- Keep the product root limited to `src/`, ignored `target/` when used, and
  necessary project entry/build manifests, concise README/licensing and Git/CI
  configuration. Keep component source, build/packaging automation, test setup
  and resource definitions in the source hierarchy instead of accumulating
  unrelated root-level `plugins`, `recipes`, `release`, `test`/`tests`, `tools`,
  `vr` or `work` trees. Preserve source dependencies and licences when moving them.
  Credentials, machine bindings, raw captures and live saves remain outside Git.

## Branches and integration

- Keep the source, source resources, configuration and maintained documentation
  corresponding to every released product in branch `main`, directly or through
  the repository's reviewed merge/pull-request procedure. Include reusable test
  source in `src/test/` on `main`; it does not have to ship to users. A tag or
  downloadable archive alone is not integration of the corresponding source.
- Continue unfinished work on one active development branch based on the latest
  released `main`. Reuse that branch for the next backlog slice instead of
  accumulating branches for completed tasks. Do not silently include unfinished
  work in a release.
- After integrating completed work, remove obsolete task branches only after
  verifying the canonical remote, fresh remote refs, absence of unique commits
  relative to the destination and all linked worktrees. Preserve unpublished
  changes and remove a linked worktree only within the current task's authority.
  Never use forced branch deletion or reset as proof of integration.
- Preserve historical release tags and downloadable release assets. Removing an
  obsolete branch or generated files from the current tree does not require
  deleting release history or rewriting old commits.

## Release artifacts and metadata

The owner explicitly made the end-user package boundary a standing rule for all
chats and developments on 31 October 2026: "это правило для всех и всегда. Сохрани
его, как общее знание." The selected rule was: "в игровом архиве будут готовые
игровые файлы, установщик и необходимые уведомления об авторстве и лицензиях.
Код и инструкции сборки останутся в GitHub". The owner separately requested
delivery of this clarification to the existing Morphbench chat.

- End-user archives contain only the files needed to install/run/use that
  product: runtime assets/code, installer/configuration, required copyright and
  licence notices and brief necessary user instructions. For a game mod these
  are the ready game files, not another build environment.
- Do not nest additional C++ or other developer-source bundles, compilers/build
  toolchains, developer rebuild directions or test fixtures inside a runtime
  archive. Keep the matching maintained source and rebuild directions on GitHub,
  identified by the exact release source commit. Include required source-
  availability/offering notices and accessible matching source references;
  verify the applicable component licences rather than dropping their obligations.
  Readable public source is not, by itself, an open-source or redistribution grant.
- Classify by runtime purpose, not extension: Python/JavaScript files needed by
  an installed interpreted application or plugin are runtime code. A required
  interpreter/library is a runtime dependency. Do not remove Morphbench's Python,
  browser scripts or other necessary runtime components by labelling all code
  as development material.
- An explicitly identified developer/source/SDK product may have a different
  declared purpose and contents. Keep such delivery separate from the ordinary
  working-mod/runtime archive; do not use the label to bypass its minimality
  rule. An optional `test_` archive also remains separate, never nested in the
  working archive.
- Build a release from a known source commit with pinned dependencies and
  reproducible build/packaging instructions. Record archive identity/hash and
  the matching source commit; do not relabel a changed archive as already tested.
  Publish the matching source on `main` and the downloadable archive as a release
  asset or on the product's distribution site, not inside the Git source tree.
- A mod release normally supplies one complete working-mod archive. Do not split
  the same product into base/distribution/trial archives without an actual
  installation requirement. If separately downloadable fixtures are useful,
  supply one optional `test_` archive; reusable test source still belongs in
  `src/test/`. Independently released tools/plugins have their own repository
  and package rather than becoming extra pieces of the game's installer.
- Check completeness and minimality against the actual archive and serialized
  installer, including every supported choice. Include required runtime files,
  selected resources, notices and the required source-availability references;
  corresponding source/build instructions follow the separate delivery boundary
  above. Exclude test actors/scenes, development tools, backups, duplicate
  payloads and unrelated third-party material from the working installation.
  Check all transitive dependencies and selected installer variants; prove an
  actual manager installation/accounting when installation is in scope.
- On Nexus, keep the public file display name descriptive and version-free;
  enter the version in its separate metadata field. Keep source commit, version,
  archive hash, dependency/installer choices and factual publication state in
  the release record. An upload, quarantine review and downloadable release are
  separate states. Preserve truthful runtime coverage and unresolved limitations.

## Bounded cleanup

- After preserving release/test source and required evidence, clean only verified
  task-owned temporary files. Do not remove owner originals, required inputs,
  live-session files, rollback material still needed for an unresolved issue or
  restoration custody. Record the scope and result of cleanup.
- Resolve exact absolute targets within the intended workspace before cleanup.
  Verify that publication/work is complete where relevant and that all native
  and separately held test-environment restoration has finished. A lock or
  unresolved restoration/publication issue delays the affected cleanup; it does
  not authorize bypassing guards, inventing a successful receipt or sweeping
  other projects. Keep the final archive and necessary source/provenance.

## Boundaries and exceptions

This is a working default, not an instruction to sweep other repositories or
rename their branches without a task. Do not delete branches belonging to other
chats merely because this policy exists. Coordinate any worktree still in use.
Preserve required protected, upstream-tracking, maintenance and service branches;
record why they are required rather than forcing an exact total of two branches.
The default is one active product-development branch in addition to `main`.
Temporary review branches may exist while their actual review is pending and
should be removed after safe integration.

Do not apply the two-branch product model to the shared journal's existing
`projects/<id>` ownership branches, `requests/<id>` delivery branches or adapter
session lifecycle. Those are required service branches governed by the journal
architecture and save procedure; changing that architecture requires its own
direct task. Their service layout is also outside this product source-layout
rule. Likewise, do not rename a third-party upstream's canonical branch, rewrite
its required layout or lose fork provenance to imitate the product default.

Publication, delivery and runtime acceptance remain separate facts. A merge does
not prove that an uploaded archive is downloadable or that a game test passed.
Preserve repository-specific review, qualification and restoration requirements.

For this journal's COMMON releases, continue to use
`infrastructure/deploy/knowledge/releases.md` and `save.py`; this policy does not
authorize bypassing its pull request or release controls.
