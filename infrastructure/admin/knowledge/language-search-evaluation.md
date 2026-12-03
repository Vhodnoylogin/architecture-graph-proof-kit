# Language and retrieval correction evaluation

Tags: архитектура, токены, аудит

English remains the default language for new curated knowledge and internal agent reports.
The audit did not establish that choosing English alone fixes retrieval or reduces complete
successful-task usage. The release combines a sense dictionary, lexical normalization,
persistent retrieval features and bounded context preparation. It makes no inference calls.

## Method and scope

Baseline main: `aace890522537d2eaa45d798634d88c0749ccb56` (search version 2).
Implementation: search version 3, Windows/Python 3.12, 2026-10-04.
Use frozen own-project source captures, identical logical paths, indexed source units and queries;
never evaluate by scanning unrelated live journals. Captured NiFi and Daily Tasks journals were
copied for this audit. Later live edits are not part of these measurements.

The morphology diagnostic contains 20 matched short English/Russian instruction pairs and four
query variants per language: 80 cases per matrix cell. Each case has one labelled relevant page
and three unrelated distractors. These are hand-selected diagnostics, not representative recall
or precision estimates. New features and dictionaries change alongside normalization, so the
release comparison cannot isolate a causal effect of authoring language.

## Measured retrieval

| Query language -> source language | Baseline correct source | New correct source |
|---|---:|---:|
| English -> English | 49/80 | 70/80 |
| Russian -> Russian | 46/80 | 61/80 |
| Russian -> English | 14/80 | 40/80 |
| English -> Russian | 10/80 | 49/80 |

The labelled source ranked first whenever found in these small fixtures. Misses remain: Russian
folding is incomplete, English stemming does not handle all irregular/derived forms, and the
shared dictionary is deliberately finite. A missing concept is not replaced by a broad synonym.

| Frozen project query set | Baseline source in first five | New source in first five |
|---|---:|---:|
| NiFi | 12/16 | 12/16 |
| Daily Tasks | 11/16 | 13/16 |

Indexed and exhaustive version-3 rankings were identical for all 32 project queries. Query timing
measures candidate retrieval separately from inventory validation, CLI startup and whole tasks.
Persistent features trade extra disposable database space and rebuild CPU for less repeated query
parsing. Detailed timing is recorded locally; it is neither a guaranteed speedup nor token savings.

The final local run took three timings per query and compared the median of per-query medians
after indexing identical frozen source units. It ran after the integration and agent jobs ended.

| Project | Baseline candidate retrieval median | New median | New derived database |
|---|---:|---:|---:|
| NiFi | 85.3 ms | 34.6 ms | about 12.3 MB |
| Daily Tasks | 107.1 ms | 25.6 ms | about 14.8 MB |

These are warm local retrieval measurements, excluding inventory hashing, process startup and
index construction. The remaining mandatory inventory scan may dominate total CLI latency.

## Context and token limits

The previous 12,000-character default could not carry the mandatory context of either captured
project. Compact English common maps retain the mandatory rules and load procedures on demand.
This evaluation used a default of 32,000 serialized characters. The current default and retry
behavior are documented in [decisions and context](decisions-and-context.md#question-specific-packet).

| Frozen project | Mandatory-only packet | Complete default packet | Included optional items |
|---|---:|---:|---:|
| NiFi | 18,356 characters | 23,903 characters | 2 |
| Daily Tasks | 20,838 characters | 26,385 characters | 2 |

Both packets contain three complete required maps. Sizing fixtures omit copied attestations only
inside disposable copies so stale pre-edit checks do not confound this measurement. Deployment
tests retain freshness enforcement and reviewed source fingerprints.

Under the named public `o200k_base` encoding, the 20 matched English sentences used 114 tokens
versus 206 for Russian (44.66% fewer); `cl100k_base` used 114 versus 323 (64.71% fewer).
These are tiny paired text measurements under tiktoken 0.14.0, not the active provider's bill.
Changed-file captures used about 12.9% fewer o200k tokens for NiFi and 8.0% fewer for Daily Tasks;
the rewrites added information, so these percentages are not pure translation effects.
No controlled paired model task was run. Output, child, retry, cache and equal-quality costs remain
unmeasured. The optional exact named-encoding packet cap and protocol-2 usage evidence are tools
for future measurement, not proof that this release already saved total model tokens.

## Repairs and verification

- Resolve tentative tags to stable meaning IDs, with definitions and broader relations. Ambiguous
  `замок` exposes castle and door-lock; `сооружение` selects the former, `запор` the latter.
- Keep exact sense identities separate from stems, preserve legacy canonical IDs and report alias
  collisions. Phrase aliases require contiguous original words; literal words remain searchable.
- Store normalized features, dictionary snapshots and all-channel postings transactionally. Public
  reads use one snapshot; indexed/full-scan parity and more than 1,024 units have regressions.
- Preserve fitting whole relevant paragraphs when neighbours are too large; cache pinned parsing
  per packet, skip exhausted optional parsing, and disclose bounded optional evidence coverage.
- Return workable mandatory retry budgets; reject a decision-export file that arrives during a
  pack. Never truncate mandatory maps, decisions or goals to make a success response fit.
- Bind quality evidence to actual inputs, conditions, outputs and metric-file bytes. Reject a
  reused baseline report, unknown/warmed cache, changed provider/client or legacy declarations.
- Review common attestations against changed sources instead of having indexing claim validity.

215 unit tests and all 23 isolated deployment/two-machine integration scenarios passed on
Windows/Python 3.12 with sandbox cleanup. Two bounded agents independently criticized their
neighbouring contracts and rechecked repaired counterexamples. Release verification is
recorded in the attestation and pull-request checks. Hashes/checker labels establish local
consistency, not authenticity or authority. Earlier audit evidence is retained in check history.

## Next expansion points

Prioritize owner-labelled misses and precision distractors over adding broad automatic synonyms.
Add new senses with definitions and equivalent phrases only after checking ambiguity and historical
ID collisions. Dictionary linting and scope-safe extensions already support this work.

The index currently rebuilds as a whole. Incremental per-source invalidation could reduce rebuild
CPU for larger corpora, but must preserve deletion detection, dictionary-wide changes, transaction
snapshots and exhaustive parity. Measure inventory I/O before optimizing only candidate lookup.

A later controlled task experiment should use fixed input artifacts and quality criteria, separate
condition/result evidence, complete root/child/retry usage and observed cache/client settings.
Keep original-language evidence alongside English summaries. Protocol: `usage-evaluation.md`.

Local audit artifacts: `local/language-evaluation-20261004/{results,supplement,implementation-results,
implementation-cross-language}.json`, frozen snapshots and their evaluation scripts beside the
architecture checkout. Raw project captures are not part of the common release.
