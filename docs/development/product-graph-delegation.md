# Moving existing product graph assertions to a product repository

Suppose the saved Dolt graph contains this feature and its ownership edge.

```json
{"id":"work","kind":"feature","payload":{"title":"Archived journal copy","state":"declared"}}
```

```json
{"relation":"belongs-to","source_id":"work","target_id":"app"}
```

Commit the canonical graph in the product repository at `docs/development/graph-snapshot.json`. For example, the product can keep the stable ID while updating its implementation state.

```json
{
  "version": 1,
  "product": "app",
  "nodes": [
    {"id":"work","kind":"feature","payload":{"title":"Active","state":"implemented"}}
  ],
  "edges": [
    {"relation":"belongs-to","source_id":"work","target_id":"app"}
  ]
}
```

In the journal's `projects/<project>/index/graph-sources.json`, select that product commit in a `snapshot` entry and add this `delegation` field.

```json
{
  "nodes": [{"id":"work","sha256":"290e5bb1c71d9c53543e85a911927347aa661e7b57e4ab2e7c28792e64653c92"}],
  "edges": [{
    "relation":"belongs-to","source_id":"work","target_id":"app",
    "sha256":"acb006a87729f4bc782903cd121be16d371dfaa7e753c585e38d856bab186a83"
  }]
}
```

Each digest covers the complete original decoded Dolt node or edge, encoded with AGPK's canonical JSON (`assertion_digest`). The reader verifies the original product owner, resolves the canonical file at the exact product commit and applies the delegation only to the named assertions. A changed Dolt assertion requires review of its new digest. Other Dolt edges continue to refer to stable node IDs.

A product may retire the feature by omitting that node and its delegated edge in a later snapshot. Update the product commit in the journal's manifest. Outstanding references, historical links, capability identity and dependency pins are checked during the rebuild. A previously accepted revision can always be reconstructed from its original Git and Dolt objects. The output records each delegated node as present or retired and retains the reviewed Dolt digest. The original Dolt rows remain valid for clients using earlier pins.

Typed coordination edges between project-owned parts can be versioned in the manifest's `links` array. Changing a dependency on a previously pinned capability still requires the normal AGPK adoption evidence.

## Generate the first product snapshot

With the deployed tools on the Python import path, run the following read-only preparation against the selected journal revision and its matching product checkout.

```python
from federated_graph_sources import prepare_product_snapshot

packet = prepare_product_snapshot(journal, project, journal_commit, product, checkout, product_commit)
```

The packet contains the complete canonical document for the directly owned feature, interface, symbol and capability nodes, the exact delegation field for the journal manifest, and both source identities under `basis`. Cross-product links, adoption history, observed evidence, change records, dependency pins and replacement lineage stay in the journal. Review the returned packet before committing the canonical document on the product's graph ref.

For a descendant commit containing only the canonical graph change, set `commit` in the journal manifest to the new graph ref's full SHA and `implementationCommit` to the original full product SHA. The loader checks ancestry and compares both Git trees, including file modes and submodule entries. Every difference must be confined to `docs/development/graph-snapshot.json`. Existing release and test records continue to refer to the implementation that originally produced them.
