# Canonical tag senses

Tags: инструменты, сущность, архитектура

`infrastructure/admin/tools/tag-senses.json` is the shared authoritative dictionary of
canonical senses and equivalent alias phrases. Each stable ID identifies one meaning and
has a definition, kind, category, optional context hints and multilingual aliases.
Existing Russian IDs remain unchanged. Historical tag lines and entity names are not rewritten.
Project-local `projects/<id>/knowledge/tag-aliases.json` overlays add names to existing meanings
without copying or changing shared definitions. The legacy shared/project `tags.md` tables remain supported as `(tag, meaning, stems)` rows.
Definitions in these tables do not generate new IDs or alias phrases.

## Meaning and ambiguity

Aliases identify equivalent expressions of the same sense. A broader category is a separate
canonical sense linked through `broader`; it is never a synonym. `castle` is narrower than
`building` and `fortress`, which descend from `structure` (`сооружение`). `door-lock` descends
from `door-fastener` (`запор`, `механизм удержания двери`) and `mechanism`. The Russian phrase
`замок` is an alias of both senses and resolves as `ambiguous`, with both IDs and definitions.
The resolver never chooses the first candidate or merges their synonyms.

A canonical ID resolves directly. An optional `sense_id` selects a candidate by canonical ID;
an optional `parent` selects only candidates descending from that known ancestor. An ancestor
may be named by its ID or an unambiguous alias. Invalid, unrelated or ambiguous hints resolve
as `unknown`. Context and category strings describe the alternatives; they do not automatically
choose a sense. Case and repeated whitespace are normalized; matching uses complete phrases,
without arbitrary substring matching, stemming, accent removal, AI or network calls.

## Integration

```python
from semantic_tags import load_dictionary

dictionary = load_dictionary(vocab=load_vocab())
result = dictionary.resolve("замок")
assert result.status == "ambiguous"
assert result.canonical_ids == ("castle", "door-lock")
assert dictionary.resolve("замок", parent="building").canonical_id == "castle"
assert dictionary.resolve("замок", sense_id="door-lock").canonical_id == "door-lock"

selected, unresolved = dictionary.resolve_explicit(raw_tags)
equivalents = dictionary.expand_tag("castle")
snapshot = dictionary.to_dict()
# Store this snapshot with the indexed source hashes and features.
```

`Resolution` exposes `status` (`resolved`, `ambiguous`, `unknown`), `canonical_ids`,
`canonical_id` (only for a resolved result), `candidates` (`Sense` objects with definitions)
and `reason`. `to_dict()` provides JSON-ready output. `resolve_explicit()` returns a set of
resolved IDs and a list of unresolved results. The caller must report ambiguity and must not
assign either candidate implicitly. Unknown historical raw tags can be retained separately.

`expand_tag(id)` returns the canonical ID and its unambiguous same-sense aliases, excluding
broader IDs and shared ambiguous aliases. This matters when persisting a flat retrieval tag
channel: inserting `замок` for both senses would silently mix castle and door-lock results.
Ambiguous query phrases must retain their candidate diagnostics until the user selects a sense.
Definition/category/context words are not automatically added to alias expansions.

Legacy stems remain discovery hints for topics, and exact legacy hint matching is a fallback
after canonical IDs and structured aliases. It is labeled `legacy_hint`, so a historic
`backup` -> `хранилище` topic mapping does not assert that backup and storage are synonyms.
`expand_tag(id, include_legacy=True)` explicitly opts into compatible legacy retrieval hints;
it still excludes hints resolving to another sense. `as_vocab()` exposes the catalog tuple
shape with original discovery stems plus exact unambiguous aliases. Catalog text inference
must check the resolver before assigning an ambiguous phrase; the tuple shape alone does not
carry ambiguity. Keep legacy inference and equivalent-alias retrieval channels distinct.

`load_dictionary(vocab, paths=None)` loads the bundled JSON by default. Explicit `paths`
replace that default; pass shared and active-project dictionary paths together for additive
extensions. `paths=[]` loads only legacy rows. Load only the active project's extensions;
never discover unrelated project dictionaries. Missing explicitly requested files and invalid
JSON fail closed. The deterministic SHA-256 `fingerprint` includes dictionary bytes, legacy
configuration and resolver version; persist it in search inventory to invalidate stale aliases.

## Project-local alias overlays

```json
{
  "version": 1,
  "aliases": [
    {"sense_id": "castle", "aliases": {"en": ["local citadel"]}}
  ]
}
```

Only `sense_id` and language-keyed `aliases` are allowed in an overlay row. The target must
be an existing canonical ID; an alias, unknown ID or proposal cannot create a meaning. Definition,
kind, category, context and broader relations remain owned by the base dictionary. Repeated additions
are deduplicated. Shared alias collisions remain explicit ambiguity; aliases cannot shadow structured
canonical IDs. Legacy-ID collision diagnostics retain their existing behavior.

The catalogue loads only the active project's overlay, validates its source boundary before reading
and fingerprints its bytes, including deletions. `load_dictionary(..., overlays=[path])` loads overlays
explicitly; missing or invalid requested files fail closed. Effective aliases are embedded in the pinned
dictionary snapshot, so changing the live overlay during a read cannot alter that snapshot. Subjects may
edit their own overlay without authority to modify shared infrastructure. For new meanings, propose a
defined structured sense.

Standalone CLI: `semantic_tags.py "local citadel" --overlay PATH`; repeated `--overlay` options are additive.

## Authoring and validation

A dictionary object has exactly `version: 1` and `senses: [...]`. Each row requires `id`,
`definition`, `kind` and `category`; optional fields are `context` (string list), `aliases`
(language -> phrase list) and `broader` (canonical ID list). New structured rows are the only
source of new IDs. Retain existing Russian IDs rather than adding translated duplicates.
Shared equivalent aliases may intentionally appear on multiple senses; resolution then reports
ambiguity. An alias cannot shadow another structured canonical ID. If an added shared alias
collides with a canonical ID imported only from a legacy project table, that historical ID
keeps priority; the conflicting alias is disabled and listed in `alias_conflicts`.
Snapshots retain `legacy_only_ids` and recompute these diagnostics without live file reads.
Duplicate IDs inside one file fail;
identical rows across files are additive, but conflicting duplicates fail. Dangling, self and
cyclic broader relations fail. Unknown row fields fail so misspelled controls are not ignored.

## Offline CLI

```text
python infrastructure/admin/tools/semantic_tags.py "замок"
python infrastructure/admin/tools/semantic_tags.py "замок" --sense door-lock
python infrastructure/admin/tools/semantic_tags.py "замок" --parent building
python infrastructure/admin/tools/ledger.py tag resolve "замок" --parent "сооружение"
python infrastructure/admin/tools/ledger.py tag resolve "замок" --parent "запор"
python infrastructure/admin/tools/ledger.py find castle
```

The CLI emits one JSON object. Resolution outcomes, including ambiguity and unknown phrases,
exit successfully; malformed dictionaries and read errors emit `status: error` and exit 2.
Repeated `--dictionary` options specify additive dictionary files. The standalone CLI uses
structured dictionaries; the catalog/ledger integration supplies the active legacy vocabulary.
Tests: `python -m unittest discover -s infrastructure/admin/tools/tests -p test_semantic_tags.py`.

The ledger resolver includes active-project legacy rows and structured additions, returns one
`canonical_id` only when resolved, and reports the dictionary fingerprint and alias collisions.
The agent proposes a term, resolves it, inspects alternatives if ambiguous, selects a meaning,
and uses the returned canonical ID for subsequent tagging and filtering. Unknown meanings require
a dictionary proposal with a definition; never create translated duplicate IDs automatically.
The catalog normalizes explicit tags once and stores canonical IDs. Search recognizes raw IDs and
punctuation-bearing aliases before linguistic decomposition. Punctuation and Unicode identity survive:
`api-v1` differs from `api.v1`, `C++` differs from `C#`, and `отчёт-v1` differs from `отчет-v1`.
Short or opaque IDs use an eligibility path independent of ordinary lexical stop-word filtering.
Canonical IDs do not inherit lexical word fallback: `c` is not assigned inside `c++` or `c#`.
Known filename extensions are removed for naming hints; a complete canonical filename component
keeps priority over its hyphen/underscore fragments. Complete declared nested aliases still survive.
Document annotation retains independently valid overlapping phrases; query interpretation selects its
longest valid phrase rather than duplicating votes. An ordinary wrapped line is allowed inside lexical
phrases; sentences, punctuation and blank paragraphs are boundaries. Search preserves
one indexed dictionary snapshot throughout a read. Definitions are explanation, not permissions.
