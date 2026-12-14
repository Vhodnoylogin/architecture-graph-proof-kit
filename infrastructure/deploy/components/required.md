# Required components

## Versioned database

AGPK package-backed projects use direct Dolt. The pinned executable is shared by compatible
sessions on the same local account. Each project has its own repository under
`local/dolt/projects/<id>/repository/` in the session root. The journal uses
`projects/<id>/index/dolt-head.json` to bind each Git snapshot to its exact Dolt revision.
A database revision by itself does not identify the matching requirements, tools or evidence.

Run the following in PowerShell from the verified kit source or the extracted archive.
Set both paths to absolute local paths. The lock file specifies the exact release asset for
Windows or Linux amd64. This verifies its checksum and the native executable before installing.
If the exact executable is already provisioned, the installer reuses it.

```powershell
python infrastructure/deploy/tools/dolt-install.py --root $sessionRoot --archive $doltArchive
```

Omit `--archive` to reuse a matching runtime or obtain the pinned upstream asset when
network provisioning is permitted. The normal `init-project.py` installer also ensures the
pinned runtime is present. Use the [start guide](start.md) to create an empty project or
restore an existing Git/Dolt snapshot. A cold offline restore needs the selected Git snapshot,
its Dolt transport data and every ZIP selected by that snapshot. A plain Git clone provides the
pointer, so include the project's Dolt refs or a verified backup when preparing the local source.
An older SQLite or projected Dolt journal follows the separate migration procedure before rollout.

## Graph

The graph code ships with AGPK and needs no graph server or model download. It has two
storage locations.

| Graph | Stored at | Records |
| --- | --- | --- |
| Coordinating project graph | `dependency_nodes` and `dependency_edges` in the journal's direct Dolt database | Products, features, requirement and evidence references, capabilities, version pins, change records and cross-product dependencies |
| Product development graph | `docs/development/graph/<plan-id>.json` in the product Git repository | Source changes, functions, modules, contracts, proof obligations, tests and their links, according to the enrolled workflow |

An empty new journal can return an empty graph before the Dolt graph tables exist. The
first valid edit that changes the graph provisions the tables in a direct Dolt store.
Start with one real product and feature using stable IDs, the product's repository identity
and the appropriate ownership edge. Use the [schema and initial edit example](../../admin/knowledge/dependency-graph.md#use-and-rollout).
Replace the example IDs and repository with this project's own values.

From the installed journal checkout, use this sequence with a reviewed graph patch and an
actual known capability or source-symbol ID. `show` validates the current snapshot.
`impact` reports reachable affected records with explaining edges.

```powershell
python infrastructure/deploy/tools/dependency-graph.py apply $graphEdit
python infrastructure/deploy/tools/dependency-graph.py show
python infrastructure/deploy/tools/dependency-graph.py impact $capabilityId
python infrastructure/deploy/tools/save.py --local-only "Record initial dependency graph"
```

For enrolled products, obtain a checked plan, stage the implementation and use
`product-development.py graph --product-checkout <checkout>` to generate its fragment.
Commit it with the exact product changes. Register implementation changes and dependency
adoptions through `product-development.py finish`, then save the journal. A working graph
edit is not the saved delivery. A consumer can see a replacement without changing its current pin.

For project acceptance, cold-restore the saved pair from an isolated local source, confirm the
exact source Git and Dolt revisions, compare rows, history, graph nodes and typed edges, and
read the expected trace or reverse impact. For projects with multiple products, check one known
provider-to-consumer relationship. Check the product repository's fragment separately at its
recorded source revision. The graph shows relationships and the scope of impact. Use formal
and runtime evidence for correctness claims.

[Dolt storage and recovery](../knowledge/dolt-storage.md) ·
[Database migration](../knowledge/existing-project-rollout.md) ·
[Product graph and test relations](../knowledge/product-architecture.md)

## One graph across repositories

The chat project can publish a single graph from the exact Dolt revision in the
journal, its Git manifest and the product Git revisions declared in that manifest.
The manifest lives at `projects/<project>/index/graph-sources.json`. For a product
with canonical ownership, `docs/development/graph-snapshot.json` lives in its own
repository. Existing per-plan fragments remain available at their historical pins.
The project directory lists each registered product and the coverage of its graph.

Follow [Distributed graph](../knowledge/distributed-graph.md) for ownership migration,
cross-product queries, automatic folding, publication, recovery and rollback.
