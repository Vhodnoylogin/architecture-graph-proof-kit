# Distributed project graph

A graph generation identifies the exact journal Git commit, its Dolt commit and each
product Git tree used to answer a query. A node has the same ID on both sides of a
repository boundary. A typed edge can connect nodes held in different repositories.
The project directory also lists products for which dependencies have yet to be recorded.

| Owner | Data | Version |
| --- | --- | --- |
| Chat project | Products, decisions, tracked changes, pins, test and acceptance references, coordinating nodes and edges in Dolt. Evidence files and the source manifest in journal Git. | Journal Git commit pins the Dolt commit in `projects/<project>/index/dolt-head.json`. |
| Product | Current product-owned nodes and typed edges in `Graph/graph-snapshot.json`. Per-plan fragments in `Graph/fragments/` preserve development history. | Full product Git commit in the journal manifest. |
| Local graph reader | Validated union, per-fact provenance, unfolded source graph, derived groups and publication history. | SHA-256 over the full generation. Previous active generations remain readable. |

## Follow a journal finding into a product

A project may store its journal graph in `projects/<project>/index/journal-graph.json`.
Version 1 has `project`, `nodes` and `edges`. Each node has `id`, `kind`, `title` and
`source` with the project-relative Git `path` and byte-level `sha256`. Use the project
ID as root. Edges name `source`, `relation` and `target`. Prefix an external target
with `@graph/`. Keep journal IDs local in this file. Journal relations support
navigation only. Product ownership, proof and acceptance still use native evidence.

Refresh loads this file from the same Git revision as the Dolt and product pins.
Use `graph-origin` with `@journal/<id>` for its exact source and status. A native
ID always wins a bare-name collision. Follow `graph-path` from a journal node into
native features, or use `graph-structure-path` for undirected navigation. The
`journalGraph` in `show` preserves journal edges, source status and unresolved
targets. Native counts stay compatible. The journal counts are additional.
A reference to a product detail keeps that detail visible during folding.

After reviewing the contents for sharing, a journal may retain the immutable
`local/federated-graphs/<project>/generations/<sha256>.json` under
`knowledge/graph-snapshots/`. Pass `--snapshot <file>` to a read query to examine
that revision without local product checkouts. A digest identifies the bytes.
Trust follows from the pinned journal that supplies the file. This operation
cannot publish a generation or confer product acceptance. Rebuild from the
actual repositories when current verification is needed.

## Adopt a product

1. From the installed CLI, run `federated-graph.py --journal <journal> prepare-product <id> --checkout <product> --commit <journal-sha> --product-commit <product-sha>`. The read-only result contains the current product-owned facts, their hashes and the exact basis.
2. Save its `snapshot` as `Graph/graph-snapshot.json` in the product and commit it. For a separate graph-only commit retain its implementation base. The reader verifies ancestry and compares the entire product tree outside the canonical JSON before accepting that base.
3. Commit `projects/<project>/index/graph-sources.json` in the journal. Each entry specifies the registered product ID, full commit and `mode`. For `snapshot` include the returned `delegation` when migrating journal-owned facts and the optional `implementationCommit` from step 2. For existing development fragments use `fragments`. Journal-owned cross-product assertions can go in the optional `links` list as `relation`, `source_id`, `target_id`. `manifest --product <id> <mode> <sha>` emits a starting manifest.
4. Set local paths in `local/graph-bindings/<project>.json` next to the journal checkout, as an object mapping every manifest ID to an absolute local checkout. Keep these paths on their host. Rebuild and examine the generation before activation.

For first adoption while a product is under development, an architecture owner can
publish the computed snapshot directly to a new local metadata branch. Use
`infrastructure/admin/tools/publish_graph_metadata.py --journal <journal> --project <project> --journal-commit <sha> --product <id> --checkout <product> --implementation-commit <sha>`.
The returned `manifestEntry` can be used at step 3. The publisher verifies the
parent, blob and sole changed path before creating its deterministic ref. It keeps
the product's active branch, index and working files in place.

When other chats have pending Dolt edits, save the manifest with
`save.py --local-only --scope=<scope.json> "Register product graph sources"`.
The scope lists only the manifest path, the current `gitHead`, `version: 1` and
`preserveDolt` containing the exact `base`, `staged` and `working` hashes. The
save verifies those three roots and retains the original Git pointer and database layers.

A verification chat without a product can append a result in its own
`chats/<id>/report.md` and attach one evidence node to the existing
`verification-chat` in `index/journal-graph.json`. Its scoped Git save can
retain other chats' Dolt drafts. Select both paths relative to the repository root,
give their reviewed SHA-256 values in `reviewedFiles` keyed by those exact paths,
and supply the current `gitHead` and `preserveDolt` roots as above. All references
to the same report must follow its new digest. The commit hook rechecks the pair
in the temporary index. A conflicting index edit requires a fresh review.

Each delegated fact names its former journal content by digest. The canonical product
can subsequently retire or replace its details while historical Dolt records stay
readable at their pins. The reader checks types, identities, ownership, dangling
references and protected history on every rebuild. A product with a pinned Git revision
and zero graph fragments is explicitly listed with that coverage.

## Publish and inspect

Run the CLI from the installed journal. Supply full commit and generation IDs.

```powershell
$tool = 'infrastructure/deploy/tools/federated-graph.py'
python $tool rebuild --commit $journalCommit
python $tool products --generation $generation
python $tool activate $generation --expect none
python $tool origin $node
python $tool path $sourceNode $targetNode --relation requires
python $tool show
python $tool expand $group
python $tool refresh
python $tool rollback $olderGeneration --expect $currentGeneration
```

Use the active generation instead of `none` when publishing into an existing store.
Concurrent builds can share immutable objects. Publication compares the intended
previous generation and rechecks the journal HEAD. A failed or interrupted build
leaves the published pointer intact. `refresh` runs on request or after a product
pin changes. Do not schedule it without an explicit user request. The host keeps generations in `local/federated-graphs/<project>/`.
To rebuild an old generation, retain its Git objects, the pinned Dolt revision and
the immutable product refs alongside the journal backup.

Default refresh can reuse an identical winner and rebuild up to twice after
concurrent fast-forward saves on this project branch. A different published
view, a rollback, an explicit review or an uncertain write requires inspection.
Use the existing version history for routine historical queries. Reconstruct
missing periods on an isolated copy when importing incomplete earlier records.

A protected chat can use `AGPK ["graph-current"]`, `["graph-products"]`,
`["graph-compatibility", productId]`, `["graph-origin", node]`, `["graph-path", source, target, relation]`,
`["graph-show"]`, `["graph-expand", group]` and `["graph-refresh"]` as part of the
ordinary chat workflow. Graph reading and refresh are independent of product edit admission.

## Compatibility by consumer

Run `federated-graph.py compatibility <product-id>` to compare each declared version range
with releases known to the saved graph. Use `--generation` to inspect an earlier graph.
Exact references stay visible even outside the range. A null comparison indicates a missing
declaration or an opaque release label. Read the [declaration format](../../admin/knowledge/dependency-graph.md#declare-a-version-range)
before adding a minimum. An installation or a successful test requires its own observation.

## Navigate the connected project

Every generation exposes a project root, one journal source and one source for each
pinned product checkout. Version 1 derives this structure from the saved generation
on read. It also works for archived generations without rebuilding or moving their pins.
`show` includes the root and counts. `structure` returns all structural vertices and
edges, including sources whose checkout contains zero graph fragments.

| Relation | Stored direction | Evidence |
| --- | --- | --- |
| `recorded-in` | Native node → physical source | The saved node origin at its journal Dolt revision or product commit, with the snapshot or fragment Git blob where applicable. Multiple sources may corroborate one node. |
| `source-of` | Physical source → project root | The journal identity and exact product roster recorded in the pinned generation. |

The reserved vertices use `@project/<project>`, `@source/journal/<project>` and
`@source/product/<product>`. A registered product node sometimes appears only in
the journal. Its physical origin remains the journal even when its checkout is pinned.
Historical fragment claims connect an active entity only when its ID and kind match.

Use `AGPK ["graph-structure-path", source, target]` inside a chat or
`federated-graph.py structure-path <source> <target> --generation <sha256>` to follow a
shortest route through these memberships in either direction. Each step returns the
asserted endpoints, the relation and its traversal direction. `AGPK ["graph-structure"]`
provides the complete structure through the ordinary result pages.
For a dependency, `graph-path` follows the original directed subject relations.
Two products in one project can have a structural route and zero dependency paths.

## Completion and historical detail

A verified completed change can fold two or more internal implemented features into
a single display entity. The builder reads the exact product revision, change record,
test and acceptance evidence and their digests. Open issues, retained consumer pins,
public capabilities and active prerequisites protect the detail they still reference.
With missing or changed acceptance evidence the affected details stay visible.
A primary-model Workflow 4 completion also requires the normalized proof receipt to
match the saved plan, task decision, project, product, and Git pins. Graph rebuild
checks those saved relationships and the original delivery receipts. Historical
authorization replay remains a product verification operation.
A reviewed grouping for a particular generation can be supplied with `rebuild --review`.
Use `rebuild --unfolded` to inspect the full view.

`expand` returns underlying IDs and original edges. `path` returns an ordered witness
in the original typed graph. Two unrelated members of a display group confer no path
between their consumers. Prior evidence continues to describe its original revision.

## Product layout migration

Use graph_layout.select on a pinned tree. New products use Graph at repository
root. Layout.deploy prepares Graph/fragments for present managed checkouts.
Existing legacy Git revisions retain docs/development/graph-snapshot.json and
docs/development/graph. Move both together in one new commit after updating
readers. Verify blob identity and refresh the journal pin. Dual roots are invalid.
Keep the old revision for rollback. Do not treat a combined move as a code-free
snapshot update. The generated project view remains separate from product Git.
