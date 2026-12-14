# Preview reviewed groups at a journal checkpoint

This local experiment reads one project’s saved typed graph and produces JSON on stdout. A review can group retired features and resolved issues for display. Existing IDs and original directed relations remain available from the saved Git/Dolt pair. The program runs historical SELECT queries against an already initialized, locally available Dolt store. It has no mutation or publication command.

Use Python 3.12 from the architecture checkout. Substitute the path to an isolated project journal and a full commit SHA.

```text
python -B infrastructure/admin/tools/graph_view_preview.py --journal <copy> --commit <full-git-sha>
python -B infrastructure/admin/tools/graph_view_preview.py --journal <copy> --commit <full-git-sha> --review <review.json>
python -B infrastructure/admin/tools/graph_view_preview.py --journal <copy> --commit <full-git-sha> --review <review.json> --expand archive
```

The first command returns eligible candidates and a review template. The template binds the project, full journal commit, its saved Dolt checkpoint, and canonical graph SHA-256. Put explicitly protected IDs in `keepVisible`. Add each reviewed group with a stable ID, title, and at least two distinct eligible member IDs. For example, an entry may be `{"id":"archive","title":"Retired variants","members":["old-a","old-b"]}`. An empty review leaves the full graph visible. A changed checkpoint or graph requires a new review. The file records a local selection. It carries no human signature.

New display group IDs have the `view:` prefix, outside the native node ID alphabet. Each group carries its membership digest. Nodes associated with recorded observations, evidence or immutable change/adoption history stay visible. So do open issues, active features, exact capability pins, their consumers and providers, and explicit caller protections. Features affected by open issues and the transitive prerequisites of those features and active features also stay visible.

The summary retains original edges between visible nodes. Each remaining bundle identifies the original relation, its direction, both displayed endpoints, the edge count, and the digest of the ordered original edges. Expansion reads the same reviewed snapshot and returns each member's original ID, payload, internal edges and exact external endpoints. Edges shared by two groups appear in both expansions. Deduplicate on (relation, source_id, target_id) when reconstructing the original. The `edgeBundles` array serves only as an overview. Bundle ingress and egress may concern different member nodes. Analyze paths on the expanded native edges. A shared group label conveys no reachability.

This scope covers one initialized supported journal and its saved checkpoint. Inspection uses its installed Dolt runtime and active schema binding. The preview requires retained Git/Dolt history for later expansion. Its scope excludes storage compaction and merging the latest revisions of multiple journals. Published AGPK keeps external provider and consumer pins in versioned capability/use packets. See the existing dependency graph guide for portfolio impact.

Five deterministic test methods cover exact reconstruction, ingress and egress, between-group edges, stable output under row/member permutations, explicit candidate selection, protected history, changed reviews and wrong snapshots. The accompanying five SMT queries include the case where collapsing endpoints would suggest a nonexistent path. Run the tests with `python -B -m unittest discover -s infrastructure/admin/tools/tests -p test_graph_view_preview.py`. Run the SMT file using the workstation's pinned Z3 runtime.
