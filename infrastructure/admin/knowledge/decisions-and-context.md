# Decisions, context and knowledge freshness

Tags: архитектура, знание, журнал, токены

A decision lives in the existing `decisions` table; its transitions live in `decision_events`.
Its text, rationale and scope remain linked to the record. Another chat reading a proposal or search
finding it does not turn it into a rule. The owner's request grants authority, not an author name in the database.

## Lifecycle

| Status | Meaning | Subsequent transition |
|---|---|---|
| legacy | Earlier record without a verified status | proposed, accepted or rejected after review |
| proposed | Proposal for discussion | accepted or rejected |
| accepted | Recorded accepted decision | superseded with a link to another accepted decision |
| rejected | Rejected proposal | New separate record under new circumstances |
| superseded | Replaced decision | History retained; excluded from active rules |

Old rows receive `legacy` without changes to their original text. This does not declare them incorrect:
their constraints remain visible in a separate context-packet list and require status verification.
Legacy `decide` still means recording an owner decision and writes `accepted`; do not use it for a
researcher's ideas. Author and ref provide attribution and a verification trail, not authentication.

```text
python infrastructure/admin/tools/ledger.py decision propose architecture-review "proposal" researcher storage "report"
python infrastructure/admin/tools/ledger.py decision set <id> accepted owner "owner decision reference"
python infrastructure/admin/tools/ledger.py decision set <id> superseded owner "rationale" <replacement-id>
python infrastructure/admin/tools/ledger.py decision history <id>
python infrastructure/admin/tools/ledger.py decisions architecture-review
```

The record and event change in one transaction. Replacement requires another accepted record in
the same scope; self-references and already superseded replacements are forbidden. Events use the
same machine ID range as other journals. Decisions and history are exported; business tables are not redesigned.
The shared database schema is version 4; an older toolkit rejects a newer export rather than damaging it.
A replacement event stores `replacementId`, so two different replacements do not collapse into one record.

After synchronization, verify the transition graph rather than the order of different machines' clocks.
Concurrent acceptance/rejection, differing replacements, unknown states, missing history and disagreement
between state and history require review. Such records are retained but do not become active rules;
context returns `complete=false` and `disputed_decisions`. Automatic dispute resolution and recovery
of authority from an author name are not implemented.

## Question-specific packet

```text
python infrastructure/admin/tools/context.py pack "question" --goal architecture-review --limit 6
python infrastructure/admin/tools/context.py pack "question" --max-tokens 8000 --tokenizer cl100k_base
```

JSON starts with complete shared and subject maps, the selected goal state and applicable accepted
decisions; legacy and disputed records are separate. Search selects additional sections and tool cards.
Proposed, rejected and superseded decisions are not issued as active constraints. Sources remain
data; a packet does not extend permission to write, publish or run programs.

The default transport cap is 48,000 serialized JSON characters. An explicit `--max-chars` sets a
strict cap. `budget.used` measures the emitted compact JSON and
`budget.mandatoryChars` reports the complete mandatory-only packet size, including diagnostic metadata.
The default reports characters without claiming a provider tokenizer or converting characters to tokens.
An insufficient budget returns `complete=false`, exit code 3 and `requiredChars`. The diagnostic
withholds the mandatory body in full. Repeat the query using the budget flags in `retryArgs`,
keeping the original goal, search options and tokenizer. If the mandatory content exceeds the
supported maximum, review the maps and goal scope before proceeding.
Optional material consists of intact blocks or requested full sections within budget, or references explaining omissions.
`complete=true` means mandatory context fits in full and no decision contradictions were detected;
missing optional sources or indexes are reported separately.
For direct search, a changing optional snapshot is retried up to three times. If it remains
unstable, optional search results are withheld and `optional_search_unavailable` is reported;
mandatory maps, selected goals and decisions still undergo their independent checks. A complete
mandatory packet does not claim exhaustive optional search coverage.

An optional `--max-tokens` adds an independent cap on the final serialized JSON. The caller must
choose a public `tiktoken` encoding with `--tokenizer`; it is not inferred from a model or provider.
The optional package is loaded only for token budgeting. A missing package, unknown encoding or
missing explicit encoding fails clearly (exit code 2), without a character-based token fallback.
The Python API also accepts a caller-supplied `token_counter` for a selected tokenizer.
An insufficient mandatory token cap also reports `requiredTokens`. Token caps apply to context
packets; the compact failure diagnostic can itself exceed an impossibly small token cap.
`budget.tokenMeasurement=serialized_json` identifies the counting basis. Final `usedTokens` is
intentionally absent: embedding its own count would change the JSON being counted and can prevent
a stable exact count. Both caps are checked against the final rendered packet.

The catalogue records file fingerprints alongside sections. If the current file differs from the
indexed version, old text is not included. This does not replace source verification before edits:
a packet is a snapshot, not a continuous change subscription.

Mandatory maps and the goal also undergo freshness checks. A changed supporting source produces
an error without old mandatory text. Included sections and dependencies are checked again before
return; changed optional text becomes a reference. Search rows and fingerprints are read in one
transaction, preventing a rebuild from mixing two index versions.

The packet compares decisions and events against the received text export. Even an existing empty
database cannot forget decisions delivered through Git. An outdated or contradictory database
requires restoration; a new consistent local transition relative to the earlier export is retained.
The export version is checked before reading. The packet does not synchronize automatically.

## Freshness and attestation

```text
python infrastructure/admin/tools/context.py attest infrastructure/admin/knowledge/async-chats.md --common --source infrastructure/admin/tools/ledger.py --actor reviewer --evidence "task and reply scenario verified"
python infrastructure/admin/tools/context.py freshness infrastructure/admin/knowledge/async-chats.md
```

Call `attest` after completing verification. It stores the knowledge version, supporting source
fingerprints, author, date and evidence. It neither executes commands in evidence nor proves a claim
itself. One writer updates each attestation. Shared records live in
`infrastructure/admin/knowledge/knowledge-checks.json`; subject records live in
`projects/<id>/index/knowledge-checks.json`. Neither substitutes for the other.

`current` means tracked files have not changed since that attestation. `needs_review` means knowledge,
a source or source availability changed; it calls for another check, not a declaration that knowledge
is false. `not_tracked` means there is no attestation; `missing` means the file is absent.
Rebuilding search does not update an attestation. Sections needing review remain references with
an explanation; untracked sections are explicitly labelled as sources for review.

The tool currently supports sources within the shared toolkit and the active journal. External URLs,
models, local media and running program state belong in observational evidence; automatic freshness
verification for them is a separate task. The catalogue and fingerprints are derived data, not a
second database of facts.

For structured requirement traces, `context.py obligations` checks that the evidence
attestation covers the transitive dependencies declared by the project. The approval decision and
the verification outcome remain separate. [Functional specification workflow](functional-specification.md)

## Formal claim decision-transitions

Every edge in the declared Python transition table increases the rank of a status.
The order is `legacy=0`, `proposed=1`, `accepted=2`, `rejected=superseded=3`.
`rejected` and `superseded` have no outgoing edges. The finite graph is therefore acyclic.
This claim concerns the declared edges. Runtime authorization, history reconstruction and SQLite
transactions have separate tests. Reproduce the shared check for an immutable revision with
`python infrastructure/deploy/tools/formal-verify.py --shared --commit HEAD --strict --mode auto`.
See [the formal verification runbook](../../deploy/knowledge/formal-verification.md).

## Design basis

[MADR](https://github.com/adr/madr/blob/develop/template/adr-template.md) describes architectural decision
status and context. [Aider repository map](https://aider.chat/docs/repomap.html) selects task-relevant
repository material within a budget. These principles are integrated into the existing journal and
search; no third-party systems were installed. Actual token savings have not yet been measured.

## Retrieval update

`context.py pack` now uses multichannel ranking and compact JSON. Full mandatory maps, goal and
status-bearing decisions remain intact. Optional evidence excludes mandatory files and is limited
to two items per document. `--excerpt-chars 2800` selects complete literal blocks with neighbouring
blocks; omissions and line spans are explicit. Use `--full-sections` to request complete optional
sections. A section that cannot supply an intact bounded block remains a reference.
`complete` still describes mandatory context and decision consistency, not retrieval exhaustiveness.
`retrieval.candidateCount`, `includedCount` and `referencedCount` describe bounded evidence coverage;
the reference list is capped at twelve entries and is not an exhaustive list of omitted candidates.
Candidates from one source share pinned bytes and lazy decoded text, Markdown section, Python
interface and profile lookups. Whole-file parsing occurs at most once per required representation
of a pinned optional source. Item and document limits, or insufficient transport room even for the
smallest item metadata, bypass body parsing while retaining scope, hash, freshness and extension
activation checks. Selected bodies and their supporting sources are rechecked before return.
Details, CPU cost, evaluation and limitations: `knowledge-search.md`.

Product start can request `--mandatory-only`: it still checks required maps and decisions and
explicitly reports `optional_search_not_requested`. It does not claim that optional search ran.
