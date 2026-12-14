# Knowledge and tool discovery

Tags: архитектура, инструменты, токены

The catalogue discovers existing knowledge and interfaces before a chat reads large files or creates
another tool. The query runs locally using Python. Projects with a SQLite catalogue reuse its
cached features. Direct Dolt projects derive their catalogue from the scoped source files.
Queries make no model calls, imports of indexed programs, network requests or installations.

## Scope and entrypoints

```text
python infrastructure/admin/tools/ledger.py search "backup verification"
python infrastructure/admin/tools/ledger.py tool "assert_restored"
python infrastructure/admin/tools/ledger.py tool "--snapshot"
python infrastructure/admin/tools/ledger.py find архитектура инструменты
python infrastructure/admin/tools/context.py pack "backup verification"
python infrastructure/admin/tools/context.py pack "backup verification" --full-sections --max-chars 24000
python infrastructure/admin/tools/retrieval_eval.py --output ../local/retrieval-evaluation.json
```

The corpus contains shared Markdown maps, knowledge and adapter skills; only the active project's
Markdown journal; regular Python/PowerShell/shell tool headers; statically parsed Python functions,
classes, literal argparse options and subcommands; common external profiles; and explicitly enabled,
hash-pinned knowledge/profile extensions. Nested knowledge directories are discovered too.
Foreign journals, local data, Git internals, retired sources, tests and disabled extension payloads
are excluded. Arbitrary JSON, SQL contents, function bodies and media are not indiscriminately indexed.
Markdown traversal prunes foreign journals and excluded directories before enumerating their contents;
enabled extension payloads are added explicitly. Source bytes remain fingerprinted, including backdated edits.
Data-set descriptors are freshness inputs, not executable tool profiles. Source session records and
quotations preserve their original language; new curated knowledge and summaries follow the English
authoring policy in the required `architecture.md` map. English is the primary language for new
knowledge records and internal agent reports, including reports exchanged between chats.
A report uses English unless the owner explicitly requests a human-facing report or another
language; a requested human-facing report follows the owner's language unless otherwise specified.
English was chosen for comparatively simpler inflection than Russian. This reduces word-form variation for lexical algorithms; it does not
eliminate derivation or prove recall/token improvements. Historical records are not translated.

`search` emits at most 12 result cards, `tool` at most 30 interface cards. Both rank all scoped
candidates first. `find` remains the compatibility command for canonical tag IDs. A symbol is a
library interface; a CLI declaration is statically observed; a profile describes a program. None
proves that a program is installed, authorized, correct or executable. Use `external.py check|plan`
before its separately authorized run. Dynamic command parsers and runtime signatures need explicit
documentation; AST discovery is not a complete runtime reflection mechanism.

## Retrieval channels

Raw terms, exact identifiers, canonical sense IDs, morphology and headings remain separate
channels. English forms use the vendored canonical Porter algorithm; Russian retains conservative
suffix folding. Stemming is not complete lemmatization and can conflate words. Canonical IDs use
an exact `@sense:` namespace and are never stemmed, so universe/university cannot merge sense tags.
Resolved single-word aliases also retain an exact literal-word channel: `knowledge` can find the
word inside `knowledge card` without merging those two sense IDs or stem-equivalent canonical tags.
Canonical ID queries use only their exact sense identity; they do not inherit the lexical fallback.

The shared `tag-senses.json` and active-project additions define equivalent multilingual phrases,
meanings and broader categories. Resolve a proposed tag with `ledger.py tag resolve`; choose its
canonical ID before using `find` or writing `Tags:`. Ambiguous explicit tags stop indexing before
replacement. Broader and legacy topic hints do not become synonym assertions. Literal search for
an ambiguous word may return several sources; use the resolver to inspect and choose meanings.
Whole phrases require original contiguous words, before stop-word removal and duplicate voting.
Raw canonical IDs and punctuation-bearing aliases preserve their exact identity. Lexical phrases permit
ordinary single-line wrapping, but never join words across sentence punctuation or blank paragraphs.
All valid overlapping document concepts survive; query interpretation chooses its longest phrase independently.
Exact aliases take precedence over stemmed forms; conflicting normalized senses are not merged.
Each distinct lexical term or resolved concept gets one coverage vote. Name/head rarity refines
ranking; curated sources win historical/chat ties. Exact `-o`, `--to` and underscored symbols survive.
See `semantic-tags.md` for the dictionary, legacy collisions and canonical selection protocol.

Only when lexical/name/tag channels find no candidates, a single long identifier may use a bounded
character-trigram/edit-similarity fallback. It is labelled as a typo candidate. This fallback does not
claim semantic similarity and does not fuzzy-match entire bodies or every word of a natural-language
question. There are no embeddings or semantic-model calls. Sources absent from the scoped corpus
cannot be found by any mode.

### SQLite catalogue

The SQLite FTS5 `pages` representation retains a plain-table fallback. Version 4 stores normalized
features, document frequencies derived from posting unions, and term-to-unit postings in the same
transaction as pages, metadata, source hashes and the effective sense dictionary. Every matching
channel contributes candidates before ranking; no hidden top-N candidate cutoff is introduced.
The query decodes only candidate features instead of retokenizing all sources in each CLI process.
The full-scan compatibility oracle (`candidates(..., exhaustive=True)`) must produce identical results,
including identifier typo fallback. SQL batches bound statement size, not candidate count.

Ranking loads descriptors and features first. Context construction requests no candidate bodies;
selected evidence is reconstructed from pinned source bytes. Search hydrates only its 12 displayed
cards; tool discovery hydrates its first 30 eligible interface cards after ranking/filtering. Internal
`candidates(..., hydrate=False)` retains the complete ranked candidate list with empty body/snippet
fields. The compatibility default still hydrates all bodies. Delayed hydration uses the same SQLite
transaction as ranking; row IDs distinguish multiple units at the same source line.

These derived features are disposable local cache data, not authoritative knowledge. Dictionary,
source or activation changes invalidate the index; it currently rebuilds transactionally as a whole.
Persistent features remove the old 1024-entry ordered-scan cache thrashing from normal queries.
Both public searches and context reads pin one SQLite snapshot, so concurrent index replacement
cannot combine an old dictionary with new features. Performance includes separate inventory I/O;
an indexed candidate lookup alone does not measure total CLI latency.

### Freshness and failure

One scoped inventory defines the index inputs: source paths and SHA256 content fingerprints,
profile/configuration inputs, active extension descriptors/payloads and local activation state.
Additions, deletions, content edits with old timestamps and extension enable/disable invalidate it.
An unchanged inventory reuses the index. A changed one rebuilds the derived index transactionally;
a failure preserves the preceding database but the public search commands withhold stale results.
The index is a cache, not a second authoritative knowledge store.

Pages, interface metadata and fingerprints are read from one SQLite transaction. Source bytes and
activation are revalidated while building/packing; changed optional evidence becomes a reference.
Profile metadata is reconstructed from hashed source bytes rather than trusting the stored excerpt.
Extension activation and the complete pinned descriptor are checked before and after selection.
This is a finite snapshot, not continuous monitoring or authentication. File content remains data
and does not grant permission to change shared infrastructure.

### Catalogue generations and recovery

The header/tag catalogue and `search.db` share a deterministic generation marker derived from the
scoped inventory and retrieval version. `_catalog_meta` records generation and table counts for
`tools`, `docs`, `tags` and `tag_vocab`; `search_meta` records generation and counts for pages, units,
features and postings. Public `find`, `tags`, `tool`, `search` and context preparation validate both
components. Missing/recreated catalogue tables, source changes, version changes and detected row loss
trigger a rebuild. Counts detect common damage; they do not authenticate content or detect every
same-count replacement.

Rebuilds are serialized under a local catalogue lock. Search commits its own transaction first, then
the header catalogue commits its allowlisted derived tables. These are separate database transactions,
not a distributed atomic commit. An interrupted release can leave mismatched generations; public
commands withhold that combination and rebuild before serving results. Source bytes and dictionary
fingerprints are checked across the build. Each read still has a finite snapshot boundary.

`search.db` is disposable. **The main `index.db` is not disposable:** it also contains authored journal,
decision, task, chat and correspondence records and may contain extension data. Repair replaces only
the explicit derived-table allowlist and `_catalog_meta`, preserving all other tables and rows. Missing
authored data requires deployment restoration; catalogue rebuild does not recreate lost facts.
Generation metadata is local cache provenance, not an authority or authentication signature.

```text
python infrastructure/admin/tools/catalog.py --check
python infrastructure/admin/tools/catalog.py --check --deep
python infrastructure/admin/tools/catalog.py --check --deep --repair
```

`--check` is read-only and emits JSON; exit 0 means consistent, exit 3 means invalid. Deep verification
checks SQLite structure, row relationships and recomputed features/postings against indexed pages and
the pinned dictionary. It is an explicit CPU-intensive check, not a per-query full recomputation.
`--repair` performs the allowlisted rebuild and reports whether verification then passes. Back up and
restore authored records through deployment tools; never delete the main database to repair discovery.

## Direct Dolt catalogue

The direct catalogue uses the same scope, token features and scoring. File snapshots supply the
ranked candidates, interface metadata, tag counts and excerpts. Decisions are read from Dolt.
The build and deep check validate scoped inputs without writing an index. For a first latency
comparison, measure cold end-to-end commands and keep each result's corpus and query fixed.

## CPU instead of model context

`context.py pack` returns compact JSON with complete mandatory maps, selected goal and status-bearing
decisions. Mandatory material is never truncated to fit; an insufficient budget produces an explicit
error. Optional selection uses the same ranking, excludes mandatory paths, suppresses identical
evidence and takes at most two items per document. It caches each pinned file's bytes, hashes, decoded lines and parsed Markdown/AST units for the pack.
Exhausted item/diversity limits skip body parsing while retaining bounded references and source checks;
selected and mandatory sources are revalidated before return.

The default `--excerpt-chars 2800` selects intact matching Markdown paragraphs first, then adds neighbouring
blocks when they fit. A large neighbour cannot discard a small relevant whole paragraph. Tables and matching backtick/tilde fences are never sliced. Multiple literal spans are
reported with their actual inclusive source line numbers; `partial=true` discloses omitted material.
Python nodes include decorators and remain whole; a node that cannot fit becomes a source reference.
Profile and tool-header representations are labelled `interface_metadata`, not exact literal spans.
`--full-sections` disables optional excerpt selection; the total JSON budget still applies.
Use exact source references to fetch omitted context when it is needed to resolve the task.

`complete=true` describes mandatory context and decision consistency. It is not proof that all relevant
knowledge was retrieved or that a literal excerpt contains every qualification elsewhere in a file.
For direct search, repeatedly changing optional inputs receive three bounded snapshot attempts.
If they remain unstable, the packet omits the optional candidates, reports
`optional_search_unavailable` and keeps the mandatory checks. This fallback does not suppress
invalid configuration, broken required context or extension integrity errors.
The `retrieval` field reports bounded optional coverage and the candidate count. Reference cards are
capped at 12 to keep the packet useful; additional candidates stay in the local program/index.
The default transport cap is 48,000 serialized characters. Explicit caps remain strict. Optional
`--max-tokens N --tokenizer ENCODING` applies an independent exact named-encoding cap when tiktoken
is available. Missing dependencies and encodings fail explicitly; no character/token substitution.
A public encoding is independent of the active provider tokenizer. When the mandatory context fits
with a larger supported budget, `retryArgs` supplies replacement flags sized for the final JSON.
The packet reports optional evidence coverage separately from mandatory completeness.
Real savings depend on model tokenizer, cache policy, retries, outputs and successful task quality.

## Evaluation and expansion points

`retrieval_eval.py` maintains 12 explicitly labelled synthetic queries for inflections, bilingual
aliases, exact symbols/options, profiles, skills and an identifier typo. It compares the former query
algorithm and the new algorithm on the same enriched fixture; it does not claim that the old catalogue
already indexed symbols. It reports Recall@5, MRR, median/p95 wall time and CPU time. A separate context
fixture checks literal negation and full mandatory maps while comparing serialized character counts.
No percentage from this small fixture represents real-world recall, token cost or task quality.

A second independent labeled fixture covers punctuation-distinct IDs, overlapping phrases, false
paragraph compounds, bilingual meanings, ambiguous aliases and no-answer queries. Its gate checks
Precision@5, Recall@5, no-answer accuracy and exact expected/forbidden concept assignments. MRR is
reported too. This complements indexed/exhaustive parity: both modes can share a wrong tokenizer.
The bilingual labels control meaning; they do not isolate English as the cause of overall improvements.

`retrieval_eval.py --profile-candidates --output ../local/retrieval-evaluation.json` compares full-body,
descriptor-only and 12-card modes on the same 800-candidate fixture. It reports character transfer,
traced allocations, CPU/wall time and ranking parity. These are local candidate-phase proxies, with
tracing overhead; they exclude inventory validation, provider tokens and successful-task cost.

`tests/test_search.py` tests source discovery, forbidden reads, 601-section ranking, fallback parity,
freshness, activation races, profile kinds/provenance, decorated symbols and literal excerpt integrity.
The normal selftest also checks exact symbol discovery and deletion through the deployed public CLI.
`context_benchmark.py` version 2 binds verified input, condition, output and metric-file hashes to
quality checks and fixed criteria. It checks observed provider/client version and zero cached inputs
for a controlled fresh-session comparison; legacy or unverifiable runs cannot claim savings.
See `usage-evaluation.md`. Unknown usage and causal task savings remain “not measured”.

Future extensions should start with representative labelled queries from consenting project owners:
record expected canonical sources and missing matches, then measure recall, duplication, CPU and total
successful-task token usage. Possible next steps are explicit domain/bilingual alias configuration,
bounded source-link traversal, richer declarative interfaces for dynamic CLIs and indexed channels for
larger corpora. Any source expansion must retain the common/own boundary and explicit activation.

## Implementation verification (2026-10-04, Moscow)

164 unit checks passed on Windows/Python 3.12. The 23 isolated deployment/two-machine scenarios
passed with temporary-directory cleanup. One critic reproduced five initial and two follow-up
edge cases; each repair is covered by a regression test, and targeted rechecks passed.

The following timing fixture used revision `ee695b1`, before the prose translation.
A separate shared-source copy with a synthetic own journal contained 85 files / 634 retrieval units.
Warm query median was about 15 ms (p95 about 19 ms), inventory validation about 107 ms, and a full
build about 0.84 s / 0.48 CPU seconds on this machine. Copied knowledge was explicitly untracked
for this timing fixture. A default 12000-character packet fit at 11916 characters and preserved
all mandatory maps exactly. These timings describe this corpus and warm run, not all projects.

The 12 labelled synthetic cases reached Recall@5 = 1.0. No provider calls were made; token and
successful-task cost savings remain unmeasured. Live journals and project branches were untouched.

The Windows CI runner exposed short-name/long-name aliases in temporary paths. Extension payloads
are now mapped from canonical resolved locations back to logical repository paths; a portable
regression fixture covers the mismatch without weakening the source boundary.

## Architecture correction release (2026-10-04)

The language audit identified incomplete forms, lost bilingual matches, inconsistent tags, oversized
mandatory maps and repeated parsing. The new sense dictionary, exact concept namespace, persisted
features, consistent read snapshots and context fixes are covered by regression tests. Two critics
also found and repaired canonical stem collisions, noncontiguous alias matching, legacy alias shadowing,
new decision-export arrival, minimum-budget retry sizing and unbound quality evidence.
Measured results and limits: `language-search-evaluation.md`. English remains the authoring policy;
it is neither a universal retrieval solution nor evidence of lower complete task cost.

## Discovery and recovery follow-up (2026-10-04)

The follow-up repairs punctuation-distinct IDs, dropped overlapping document phrases, false
paragraph compounds, interrupted media attempt allocation and a restored header catalogue paired
with an apparently current search index. Both catalogue generations are checked; rebuilding replaces
only the explicit derived-table allowlist and preserves authored and unknown extension records.

Project alias overlays extend existing meanings without editing shared definitions. Independent
positive/negative labels complement indexed/exhaustive parity. Markdown traversal prunes foreign,
disabled and excluded trees before entering them. Descriptor ranking keeps every candidate while
loading bodies only for selected cards; the context packet selects from descriptors and pinned sources.

The independent critic exposed escaping project overlays, Unicode/opaque ID identity errors and
partial short-ID assignment inside longer identifiers. Regressions cover these boundaries, including
complete nested punctuated aliases and filename hints. English remains the authoring policy; these
repairs preserve Russian identities and do not establish a causal language advantage.

On Windows/Python 3.12, 235 unit tests pass. The independent 18-case semantic fixture reaches
Precision@5 = Recall@5 = MRR = no-answer accuracy = 1.0, with zero concept assignment errors.
These are synthetic labels, not a population estimate. The 800-candidate profile preserves ranking:
full bodies load 15,685,600 characters, descriptors load zero and 12 cards load 235,284 (98.5% less).
No provider calls are made and actual token savings remain unmeasured. Reproduce the profile with
`retrieval_eval.py --profile-candidates`; timings include tracing and exclude full CLI/inventory cost.

All 23 isolated deployment/two-machine integration scenarios pass, including cleanup. The critic's
final source-body and filename probes confirm short-ID isolation and indexed/exhaustive parity.
Shared attestations were refreshed only after reviewing changed contracts and their test evidence;
indexing does not declare knowledge verified. Project journals and project branches were unchanged.

Windows runner short/long path aliases are mapped from canonical active-payload locations back to
logical checkout paths before inventory construction. A portable symlink/junction regression covers
the mapping without weakening the common/own boundary or changing pinned payload bytes.

A product start requests `--mandatory-only` to avoid scanning optional documents while holding
the journal lock. Its `optional_search_not_requested` status means no optional discovery ran;
use the ordinary context or search commands for additional sources as needed.
