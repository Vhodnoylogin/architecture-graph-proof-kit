# Dependency graph for project development

Tags: архитектура, хранилище, знание

The graph extends [ARCH-08](unified-architecture.md) with traceability from approved behavior to
code, development plans and the capabilities of other products. Each project owns its graph. A
project can contain several independently released products, mods and tools. A product identifier
and a project journal identifier have separate roles.

The coordinating graph records feature ownership, published capability versions, consumers,
changed source commits and evidence. A Workflow 3 product also appends its reviewed
[architecture topology](../../deploy/knowledge/product-architecture.md) with the implementation
in its own Git history. That topology records requirements, module contracts, source symbols,
typed dependencies and work items. A selected proof follows explicit judgment dependencies.
Proof conclusions and observed code behavior keep distinct evidence in the journal.

The baseline at `71f7631816c9c62bebe500b7904fdc9426847cf9` specifies direct Dolt and proof-based
knowledge. The direct backend already stores project facts and evidence and can restore a pinned
snapshot. The existing requirements manifest tracks premises, obligations and evidence inputs in
Git. The baseline has no general development graph or automatic determination of program
conformance. The Repo Admin working branch observed at `5ca370dc7b9bcccf3e7da75e3d8890b1c20d53d8`
predates that common architecture release. Availability in the shared toolkit and adoption by a live
project are separate outcomes. [Current storage procedures](../../deploy/knowledge/dolt-storage.md)
· [Requirements and evidence](functional-specification.md)

Direct Dolt by default and exact read-only attachment remain implementation goals of the published
architecture. The examined deployer can still initialize a Dolt project with a local projection,
and its attachment path can synchronize remote state. The graph requires an already active direct
Dolt descriptor. [Architecture proof and deployment correspondence](formal/unified-architecture/README.md)

## Source material and design choices

`Game_Graph_Development_Package.zip` contains three documents. The reviewed archive SHA-256 is
`3e98d293168ae9e8f7517e6250aae91521a2f8c3e29c41bcae812833649e65bb`.

| File | Design adapted here |
| --- | --- |
| `01_Graph_Concept.docx` | Typed dependencies, authoritative facts, separate history and plans, and reverse impact lookup. The bridge example illustrates a choice between two routes and the simultaneous need for route, cargo, carrier and time. Require explicit conjunctions, alternatives, negation and unknowns inside a contract. |
| `02_Graph_Implementation_Spec.docx` | Versioned inputs, explicit provenance, a replayable explanation, idempotent effects, and an incremental reverse index. Its acceptance cases distinguish a missing alternative, a bounded search with no result and a proved impossibility. Its evidence section distinguishes a valid reference from an entailment. |
| `03_Development_Chat_Prompt.txt` | An archived assignment for an implementation in a game. Its relevant design advice is to begin with authoritative data, reuse existing mechanisms and verify a reproducible vertical slice. |

The adapted graph describes development. A structural edge indicates a possible effect of change. A
causal claim requires a recorded action, an observation or an applicable rule. The archive's game
planner, character beliefs and event execution are domain-specific. Automated symbol discovery may
propose structural edges. It takes a reviewed contract to explain what behavior those symbols
provide. The project graph and its core checks work without a language model.

## One graph, three views

```mermaid
flowchart LR
    Idea[Feature idea] -->|motivates| Feature[Consumer feature]
    Requirement[Approved requirement] -->|specifies| Feature
    Requirement -->|defines| Contract[Observable contract]
    Contract -->|exercised-via| Interface[Public interface]
    Interface -->|delegates-to| Symbol[Pinned source symbol]
    Contract -->|checked-by| Obligation[Verification obligation]
    Evidence[Versioned evidence] -->|supports| Obligation
    Feature -->|uses-test| Capability[Versioned provider capability]
    Provider[Provider feature] -->|provides| Capability
    Observation[Run observation] -->|observed-with| Capability
    Observation -->|reports| Issue[Provider issue]
    Issue -->|affects| Capability
```

| View | Elements and questions |
| --- | --- |
| Requirements and implementation | A `requirement` specifies a `contract`, an `interface` exposes the observable boundary, and a `symbol` locates a module, class or function in a product revision. Trace an `obligation` and its `evidence` through the tested or proved interface. Trace a symbol change in the reverse direction to the obligations it may affect. |
| Development lifecycle | A `feature` links to its owner-approved requirement, planned scope, implementation and observations. Record an idea as a proposal with its rationale. Connect it with `motivates` and retain it if deferred or superseded. Track planned, declared and implemented behavior separately from the availability of applicable evidence. An implemented feature may still have open obligations. |
| Dependencies between products | A consumer feature uses a provider's named `capability` for tests, runtime, builds or operations. Start with the provider capability to find recorded consumers. A feedback trail connects an `observation` to an `issue`, the capability and the next reviewed change. |

Stable node IDs resolve within the owning project. The graph supports `product`, `feature`,
`requirement`, `contract`, `interface`, `symbol`, `obligation`, `evidence`, `capability`,
`observation` and `issue` nodes. `belongs-to` and `specifies` express ownership and specification.
`defines`, `exercised-via`, `delegates-to` and `calls` describe structure and entry points.
`checked-by` and `supports` trace verification. `motivates` and `affects` describe decisions and
impact. `provides`, `requires`, `uses-test`, `uses-runtime`, `uses-build` and `uses-operations`
capture distinct dependency roles. `observed-on`, `observed-with` and `reports` preserve feedback
context. Feature states are `idea`, `planned`, `declared`, `implemented` and `retired`. Retain
earlier feature intent in Dolt history and approved functional revisions in Git. When a product
has shipped one behavior and plans a variation, track the variation as a distinct feature that
links to the existing behavior and its motivating requirement or idea.

The established `projects/<id>/knowledge/requirements.json` DAG stays authoritative for premises and
verification obligations. Keep its entry IDs on graph references. A trace through `checked-by` and
`supports` helps navigate existing requirements and receipts. Verification status comes from
applicable checked evidence. Runtime calls, design relationships and feedback can form cycles.
Impact traversal tracks visited nodes. The existing premises DAG and the graph's hard `requires`
relationships reject cycles. Use `requires` when every target is mandatory. Describe alternatives,
negative conditions and other combinations in the contract. A reachability query estimates the
possible impact. Contract expressions determine which prerequisites can jointly satisfy an
obligation.

### Example across applications

A billing service consumes a specific release of a currency converter. Its tests use
a separate ledger simulator. Model the former as a runtime dependency and the latter
as `uses-test`. A simulator update can affect the test results without changing the
deployed billing service. Each consumer can specify a range for each role.

### Declare a version range

Use a `compatibility` node for the allowed versions of a named capability. For example,
apply this edit to a graph with the consumer feature `render` and provider product `ledger`.

```json
{
  "version": 1,
  "nodes": [
    {"id": "render-api", "kind": "compatibility", "payload": {"role": "uses-runtime", "key": "api", "range": "2.3.7+"}}
  ],
  "edges": [
    {"relation": "allows", "source_id": "render", "target_id": "render-api"},
    {"relation": "from-provider", "source_id": "render-api", "target_id": "ledger"}
  ]
}
```

`2.3.7+` and `>=2.3.7` have no upper bound. Add one when the contract requires it,
as in `>=2.3.7,<3.0.0`. Use `=2.3.7` for an exact numeric requirement. Compare one to
three numeric components, padding missing components with zeros. A leading `v` is optional.
Opaque and preview labels yield `null`. An empty interval is a contradictory declaration.
A feature can declare its minimum before a release exists. Keep one declaration per feature,
role, provider and capability key. Review revisions to its payload in the saved graph.

A `uses-*` edge references an exact contract. Several references can coexist.
They do not designate an installed binary or imply a minimum version. Preserve observations
and their exact commits, digests and environments separately. Derived `range-match` routes
describe potential impact. A matching version alone provides no evidence of a passed test.

## Storage, identity and recovery

| Location | Authority |
| --- | --- |
| Owning native database at `local/dolt/projects/<id>/repository/` from the session root | The built-in optional direct-Dolt tables `dependency_nodes(id, kind, payload)` and `dependency_edges(relation, source_id, target_id)` version node and edge rows. The node payload contains graph metadata and references. Edges have a unique relation/source/target identity and indexes for traversing both directions. |
| Owning `projects/<id>/` Git journal | Approved requirement text, contract and proof inputs, decisions and evidence references. `index/dolt-head.json` fixes the native graph snapshot to the Git commit. |
| `refs/dolt/projects/<id>` and the project's published checkpoints | Native Dolt transport and retained recovery. Restore the exact commit in the Git pin using the existing native save and restore workflow. Older retained Git snapshots must still have their pinned Dolt revisions available. |
| Product repositories and release artifacts | The source repository, immutable commit, stable symbol or API ID, release and artifact digest identify the checked implementation. A version label alone can move. Retain references and access to the identified source and artifacts for the supported evidence lifetime. |

Keep the graph in the project's existing database. Reading the graph needs the active project
identity, branch scope and the local native database. In the cross-project view a consumer uses
intentionally published immutable capability descriptors. The consumer imports the descriptor with
an expected SHA-256 digest in its own scope. A descriptor identifies the provider's HTTPS
repository, stable capability key, version, exact source commit and contract digest. Verification
inputs also include the released artifact when the obligation depends on it. An import records
provenance and must be updated deliberately. The provider's private journal remains outside the
consumer's scope. Local reverse edges appear as soon as a consumer records them. A portfolio-wide
reverse index needs participation from every relevant consumer through public descriptors or
explicitly shared exports.

Require valid endpoints and relation types. A feature, interface, symbol or capability belongs to
one product. Only a feature of the owning product can provide a local capability. After a merge,
validate the combined graph before publishing its Git/Dolt snapshot. A pair of separately valid
edits can produce a combined broken dependency. Keep both parent revisions when resolving the
conflict, using the existing native recovery path. Rebuild reverse query results from the versioned
rows. Record scope and any imposed traversal limits when using the result as change evidence.

Use a stable run or event ID to identify an observation. Its graph payload records the checked
commit, artifact locator and digest. Keep collection time, tool and consumer releases, scenario,
relevant environment, result and artifact availability in its linked evidence. Duplicate delivery of
the same run must preserve one observation identity. Store bulky or sensitive logs in a permitted
artifact store or local archive and use a redacted locator. Use `observed-on` and `observed-with` to
capture which feature and capability the run concerns. A feedback trail survives later fixes and is
distinguishable from proof or owner intent.

## Verification of the original claim

The approved functionality is axiomatic for the intended system. The conformance question is a
separate proposition about what the actual implementation does. Assuming conformance while proving
conformance would make a result circular. A valid result requires a chain from the exact approved
requirement to the checked predicate and its subject.

1. Attach the owner's exact requirement revision and approval to a contract with observable inputs,
   outputs, side effects, error and boundary cases, and operating assumptions. Fix the acceptance
   threshold before checking. For example, record whether an obligation calls for a universal
   guarantee, proof in a stated bound, sampled behavior, or a performance threshold under a named
   workload. Record an independent review of the contract against the owner's statement.
2. Pin the approved formal goal by identity and digest along with the assumption set, model and
   verified entry point. Prefer checking the approved goal directly. If the candidate proves another
   property, demonstrate that it entails the approved goal under the same justified assumptions.
   Search for a case in which the candidate holds and the approved property fails. Disallow
   narrowing the domain by adding unapproved assumptions.
3. Show admission witnesses for the assumptions, meaningful and critical cases. Check for vacuity
   and run a negative control that deliberately violates the intended behavior. A resource timeout
   is an unresolved result. The solver log, model and exact input fingerprints make independent
   replay possible.
4. Bind the model or test to the exact product commit, built artifact, released configuration and,
   when relevant, the Dolt data revision. Use the real interface and observe the promised effects.
   For an implementation-level proof, establish a checked correspondence between the executable
   semantics and the property, or use a trustworthy verified extraction and the theorem's stated
   semantics. Review and tests can document correspondence evidence and sample real behavior. Record
   coverage gaps and preserve the proof as a statement about its model when a formal correspondence
   is open.
5. Write the outcome and scope to the existing evidence workflow with method, version, exact inputs,
   assumptions, reviewer and replay access. Compare it with the acceptance threshold. The graph can
   expose each recorded link. An accepted proof supports reliability only for its applicable
   assumptions and checked inputs.

For example, consider the approved claim that replaying the same confirmed event never repeats its
effect. The property "at most one effect per invocation" admits two invocations with the same event
identity and one effect in each. A counterexample of that form rejects the proposed weakening. The
real acceptance contract must quantify over event identity and retries and observe the total effect.
A solver result about a model plus a green but unrelated unit test leaves executable conformance
open.

The graph's SMT comparison evaluates a common modeled domain `A`, an approved goal `P`, a candidate
goal `C` and an admission witness `W`. It reports `covers` when `A`, `A ∧ W ∧ P ∧ C` and `A ∧ ¬P`
are satisfiable and `A ∧ C ∧ ¬P` is unsatisfiable. An admissible state violating `P` gives the
comparison a sensitivity check. A `weaker` result includes a counterexample. `covers` establishes
implication in `A`. Review the modeled domain and approved contract for fidelity, and use the
receipt from the proof of the candidate itself. This check can distinguish the two retry predicates
above even if their natural-language descriptions sound similar.

The existing [formal runner](../../deploy/knowledge/formal-verification.md) checks the declared
model and identifies its exact inputs. [Functional specification tools](functional-specification.md)
check the trace and declared-source freshness. A correspondence review checks what the original
approved requirement means and how the program realizes it. Record the scopes of the runtime
measurement, proof of the model, and any proof of executable behavior. The implication result gives
reviewers a reproducible record for the formal goal comparison.

### Pin the comparison inputs

Commit the requirement, obligation and observable contract to the owning journal in a reviewed
baseline. Retain the record of the owner's approval. The contract's JSON object uses these fields.

| Field | Meaning |
| --- | --- |
| `version` | Integer `1`. |
| `requirement`, `obligation` | IDs in the owning `requirements.json`. |
| `observable` | The agreed behavior at the real interface, including the acceptance boundary. |
| `entrypoints` | A list of objects with `repository` and `locator` matching the traced interfaces. |
| `assumptions` | An SMT-LIB prelude with declarations and assertions defining the shared domain. |
| `approved` | One Boolean SMT term for the approved property. |
| `witness` | One Boolean SMT term identifying a required admitted case. |

The graph trace connects requirement `defines` contract, contract `checked-by` obligation and
contract `exercised-via` interface. It also links the requirement to a feature with `specifies` and
the interface to source symbols with `delegates-to`. The `obligation` node's `candidate` field points
to the candidate's single Boolean SMT term in the owning `knowledge/` directory.

The `verify` command requires the full SHA of an earlier approved commit and a candidate Git
snapshot. It verifies ancestry and reads the exact graph at the Git-pinned Dolt revision. It checks
the requirement and obligation, all transitive premise entries and their Git documents and sources
against the approval. The approved contract supplies the expected entry points for the trace. The
receipt contains input digests and the conditional result. Select the approval based on the owner's
decision. The tool checks the running verifier files against the candidate Git snapshot and
records their digests. Use the existing obligations freshness checks when reusing results supported by
additional evidence. The explicit `--goal-only` comparison reports `implementationCorrespondence` as
`not-checked`. Replay the candidate's proof and verify the relevant executable evidence when
evaluating conformance.

For local iteration, `--dolt <revision>` selects an explicit revision in the active project
history and `--dolt local` selects its current native commit. This receipt records the explicit
selection. Rerun without `--dolt` against the exact saved pair when collecting evidence for a
published snapshot. The command emits a JSON receipt. Retain durable results through the existing
evidence workflow.

### Check a restricted implementation directly

Pass `--product-checkout <local-repository>` with a traced public entry point such as
`src/main/example.py:calculate`. The checker matches the checkout's origin with the product
repository and reads the exact Git blob referenced by the graph. It translates an audited fragment
of Python to a formal expression without running the source. The module contains one plain public
function that takes built-in integers. It has a single return expression using integer constants,
arguments, unary negation, addition, subtraction and conditional expressions with simple integer
comparisons. Use plain positional or keyword argument names without defaults or annotations. The
SMT domain declares the named integer arguments and `result`. Domain constraints may restrict the
inputs. The extracted return expression supplies the meaning of `result`.

The check proves that the calculated output satisfies the candidate property over the admitted
inputs, and the preceding implication check relates the candidate to the approved goal. The
receipt identifies the product revision, source and translator digests. A `proved` implementation
result applies to the pinned function's integer computation given the specified arguments and
resources sufficient for its evaluation. Integration claims require reviewed links to the deployed
entry point, caller conditions and build or runtime artifacts. For other implementation languages
or runtime interactions, use the established proof and correspondence workflow for their semantics.

The isolated Git/Dolt rollout used the approved property "for every nonnegative integer input,
return the smaller of the input and 3". It proved the property from the pinned Python function.
It rejected the candidate goal `true` and found `x = 4, result = 4` in a product revision with
an incorrect limit of 4. Changing the original statement after the approval commit blocked
replay. A clean second checkout in `off` restored the same graph and retained the same input
digests. This check used the standard save workflow against a generated Git origin.

## Day-to-day product development

Use the active journal's product map to resolve the product and its checkout. From the journal's
Git worktree, use the stable graph ID. `list` shows the registered products. If the product or
an affected capability is missing, register its reviewed identity and dependencies through the
graph workflow before relying on impact analysis.

```text
python infrastructure/deploy/tools/product-development.py list
python infrastructure/deploy/tools/product-development.py start <product-id> "<task>" --product-checkout <repo>
```

The start command includes the task's context packet, the product's features, version references
and compatibility comparisons. Provide `--goal` when the task has a saved goal. The checkout check compares its actual
remote and HEAD with the registered product and reports uncommitted work separately. Read `incomingChanges` to see newer
provider revisions that may affect the planned work. Read `openFeedback` for recorded issues and
follow-up work. If the context is over budget, repeat with the suggested `--max-chars`. Resolve
missing or disputed mandatory context before treating it as a basis for the work.

For products in `knowledge/product-controls.json`, the [controlled workflow](../../deploy/knowledge/product-controls.md)
uses a formally verified plan for a verified delivery, with the expected graph
edit and affected products. Use the record version and Git guards required by the product's
enrollment. Workflow 2 stores the product's change graph in its Git tree. This project graph
tracks the exact source revisions, evidence and connections between products. Historical records
retain their original scope.

Use the returned requirements, attachments and project tool cards to choose the checks. For a code
change, inspect the actual checkout and run its relevant build and regression tests. For a rule or
invariant, use its declared formal check when available. For a real installation or runtime
observation, follow the project procedure and record the exact artifact, environment and result.
Use profile, runtime and other state-changing tools under their own task authority. A work report
names the checks that ran, what they cover and the checks still open.

When the change or evidence is ready, record the exact source revision, affected features,
capabilities, contract or obligation links, and the observed result with its evidence reference.
Register the reviewed change in the graph with the actual product checkout:

```text
python infrastructure/deploy/tools/product-development.py finish <record.json> --product-checkout <repo>
python infrastructure/deploy/tools/save.py --local-only "Record product change and dependency impact"
```

Write one JSON record under `projects/<id>/knowledge/product-changes/` named after its `id`.
For a product outside the controlled workflow, use version 1. Include the owning `product`
graph ID, the full source `commit`, one line of `summary`,
the changed `features`, `checks` and the version 1 `graph` edit. A check has a `method`,
`outcome` and a list of project-relative evidence paths under `knowledge/`. Use `pending` for a
check still open. Existing obligation and evidence IDs remain valid for their original scope.
New provider capability nodes need their own versioned IDs, owning product and providing feature.
Attach immutable receipt identifiers or artifact digests when a result depends on external bytes.

Use `finish --check` to check a prepared record before applying it. `finish` verifies it in the
identified product checkout and registers its effect in the working graph. The project save checks
new records against the graph and commits them with the corresponding Dolt pin. A failed or
interrupted save can be retried. Keep saved change records append-only. Use a new record for a
correction, follow-up or later release.

A provider can declare an explicit `supersedes` link between versions of a capability. The
provider's finish report and the consumer's next start make the affected dependency visible.
Preserve the consumer's old `uses-*` pin and historical test results until the consumer reviews
the candidate. Plan affected checks from the recorded links. To adopt a candidate, use one
`finish` record that removes the previous `uses-*` edge and adds its explicit successor in
the same role. Include a `test`, `measurement` or `review` check with outcome `passed` and
`adoptionReceipt: {"path":"knowledge/...json","sha256":"..."}`. Its version 1 JSON records
`kind` (the check method), `outcome` (`passed`), `feature`, `role`, `previous`, `candidate`,
`providerCommit`, `consumerCommit` and an `evidence` map of project-relative paths to SHA-256
digests. The check lists the receipt and the exact evidence paths. For verification across
multiple versions, use [evidence review](#review-evidence-after-a-dependency-update).

`finish` adds an immutable adoption node alongside the consumer change record. Dolt checks
the retained references against the previous snapshot when saving or merging. Adding a
reference keeps earlier versions available. Retiring a reference through a reviewed transition
requires a checked adoption record. The journal checks the consumer change and its evidence.
Installing or testing another version does not require retiring anything.

Keep saved observation and evidence nodes and their provenance edges intact. Record a
later observation under a new ID. Dolt validates immutable provenance against each parent
before saving a merged graph.

This workflow keeps the feedback in the active journal for future work. Publication and any
messages require their ordinary authority. If a check fails, preserve the result, current pins
and next action so another chat can reproduce the issue. If graph registration is blocked, retain
the change record and diagnosis for the next attempt.

### Record a dependency review and distinguish qualification scope

Use `product-validation.py record` for an existing consumer revision that needs its scenario
checked against a changed dependency. This creates an observation in the shared Dolt graph even
when no new product commit is needed. A provider makes a candidate visible to consumers using the
versioned capability and `supersedes` relationship described above. Offer and evaluate the exact
candidate even when its qualifications are still open. The feature continues to use its existing pin
until it is explicitly adopted through the checked workflow.

Run `product-development.py start` in the bound journal with the actual consumer checkout. Use the
incoming candidate, its role and prior pin. Run the consumer scenario from the clean consumer SHA
through `product-development.py test` and retain the exact executor inputs and product outcome.
Write a separate receipt at `knowledge/product-checks/<id>.json` and pass both exact checkouts to
`product-validation.py record`. Save the receipt, all its evidence and the Dolt checkpoint. The next
`start` on the same consumer SHA includes the exact review linked to the candidate. A recorded
failure or block leaves the decision open. A passing review records what was checked and still
requires explicit adoption to move the `uses-*` edge.

The receipt uses `version` 1, `id`, `kind`, `product`, `feature`, full source `commit`, `scenario`,
`environment`, `scope`, `outcome`, `title` and `evidence`. Scope is `offline` or `live`, outcome is
`passed`, `failed` or `blocked`, and evidence maps project-relative knowledge paths to their SHA-256.
A `dependency-review` also includes `dependency` with `role`, `previous`, `candidate`,
`providerCommit` and the `runner` evidence path. A command can successfully prove that a dependency
admission was blocked. Use the scenario's outcome in the receipt and retain the runner's exit
code separately.

Record intended runtime qualifications with `kind: qualification` for each exact environment and
scope. A scope-specific scenario gate can be checked from a saved Git/Dolt pair without access to a
live system, for example `product-validation.py qualification billing <source-sha> --feature
<feature-id> --scenario <scenario-id> --scope live --environment linux --environment windows`.
`show` reads all scoped results for a source SHA. Qualification needs a passing result for every
selected environment. Missing, blocked, failed or conflicting evidence leaves readiness open.

## Use and rollout

1. In a project already using direct Dolt, choose one approved requirement, its real interface and
   source anchor, and one check or evidence record. Record the graph under the owning branch through
   the dependency graph tool. Existing projects can begin with a touched feature and an external
   capability instead of rewriting their full catalogues.
2. Validate the graph, read the trace from the requirement and run reverse impact from the
   implementation or provider capability. Record missing links as work and keep an approved
   requirement's authoritative text in its journal.
3. Save through the native Dolt and Git workflow, then restore the selected Git/Dolt pair in a clean
   project scope. Check reads in `auto` and `off`. The local `formalVerification` setting controls
   the solver with `auto` as the default. With a disabled or unavailable solver, saved facts and
   proof statuses remain readable and graph edits and observations can continue. Changed
   substantive inputs require a new applicable result before the claim can regain reliability.

From the active checkout, use the graph CLI. Replace placeholders with local node IDs, files and
commit hashes. `apply` accepts a JSON object with `version` set to `1` and arrays named `nodes`,
`edges`, `removeNodes` and `removeEdges`. Arrays may be omitted. Reapplying the same edit leaves
the same graph. The first changed edit enables the optional schema. `impact` returns each visited
node once with an explanation edge. `trace` reads the linked requirement, contract, interface,
implementation symbols, capabilities and evidence for one obligation.

Each node is an object with `id`, `kind` and a `payload` object. Each edge has `relation`,
`source_id` and `target_id`. This initial edit records one proposed feature. Add the relevant
requirements and capability links as the feature is defined.

```json
{
  "version": 1,
  "nodes": [
    {
      "id": "demo-product",
      "kind": "product",
      "payload": {"title": "Demo product", "repository": "https://github.com/example/demo"}
    },
    {
      "id": "offline-scenario",
      "kind": "feature",
      "payload": {"title": "Run an offline scenario", "state": "idea"}
    }
  ],
  "edges": [
    {"relation": "belongs-to", "source_id": "offline-scenario", "target_id": "demo-product"}
  ]
}
```

```text
python infrastructure/deploy/tools/dependency-graph.py apply <changes.json>
python infrastructure/deploy/tools/dependency-graph.py show
python infrastructure/deploy/tools/dependency-graph.py impact <capability-or-symbol-id>
python infrastructure/deploy/tools/dependency-graph.py trace <obligation-node-id>
python infrastructure/deploy/tools/save.py --local-only "Record dependency graph and verification inputs"
python infrastructure/deploy/tools/dependency-graph.py verify <obligation-node-id> --commit HEAD --approval <approved-git-sha> --goal-only
python infrastructure/deploy/tools/dependency-graph.py verify <obligation-node-id> --commit HEAD --approval <approved-git-sha> --product-checkout <local-repository>
```

To share a released capability, export the provider's capability from its Git-pinned release
snapshot and publish the reviewed JSON and its SHA-256. Import it with the expected digest and
record the relevant `uses-*` edge in the consumer. Consumers can share only the selected feature
and its capability links using `export-uses`. The portfolio query joins explicitly supplied packets
on provider repository, key, version, source commit and contract digest. Matches retain the
dependency role and the packet's SHA-256. Version 2 use packets also carry declared ranges.
The `comparisons` list reports numeric eligibility separately from the exact `matches`.
Version 1 packets remain readable. Coverage depends on the shared packets.

```text
python infrastructure/deploy/tools/dependency-graph.py export-capability <capability-id> --commit <provider-git-sha>
python infrastructure/deploy/tools/dependency-graph.py import-capability <release.json> --sha256 <digest> --product <local-provider-id> --capability <local-capability-id>
python infrastructure/deploy/tools/dependency-graph.py export-uses <feature-id> --commit <consumer-git-sha>
python infrastructure/deploy/tools/dependency-graph.py portfolio-impact <release.json> <billing-uses.json> <accounts-uses.json>
```

## Review evidence after a dependency update

`review-evidence` reads one matrix from the selected Git revision and the Dolt graph pinned by that revision. Each case selects a feature and exact obligation. The graph identifies its contract, consumer revision and the two provider versions. A linked Git receipt supplies the observed pins and original outcome. The query reports applicability for the supplied scopes. It preserves the distinction between tests, formal proofs and observations. A proof and a counterexample for the same scope surface a conflict within a case. Put competing routes for the same obligation, target and evidence kind in the same case.

```text
python infrastructure/deploy/tools/dependency-graph.py review-evidence knowledge/upgrade-matrix.json --commit HEAD
python infrastructure/deploy/tools/dependency-graph.py review-evidence knowledge/upgrade-matrix.json --commit HEAD --backend compare
```

Use matrix version 2. Set `previous` and `candidate` to capability node IDs for two releases of the same provider. Each item of `cases` has `id`, `feature`, `obligation`, `target` (`previous` or `candidate`), `kind` (`test`, `proof` or `observation`), `coverage` (`partial` or `complete`) and `routes`. Each route has `id`, the declared `approved` value (`true`, `false` or `null`), `providerRelevance`, `expected` extra scopes, `evidenceNode` and `receipt`. Set both receipt fields to `null` for an unresolved route.

A receipt is a version 1 JSON file with `obligation`, `kind`, `outcome`, `observedCapability` and `observed`. The evidence node must support the same named obligation and point to that receipt. The `observed` fields include the recorded `consumerIdentity` Git SHA and `contractDigest`, plus any extra scopes used by the matrix. For a provider-bound route use `providerRelevance: "required"` and the observed provider node in the receipt. For an independent route use `"independent"` and a null `observedCapability`. Use `"unknown"` while the route's dependency is unresolved. A missing observed provider alone cannot establish independence. The reviewed route supplies that declaration.

The default backend always computes the host Python analysis and compares it with MeTTa when a runtime is configured. With `--backend compare`, an unavailable engine fails the comparison visibly. With `--backend python` the command only uses the reference implementation. A successful MeTTa comparison corroborates the classification for this snapshot. The command labels its output `triage-only` and records the snapshot and tool digests. Applicability is conditional on the recorded scopes and route declarations. The comparison hashes the selected contract file and checks the bound consumer revision. Include a separate scope for any relevant proof premises or approval snapshot outside that file. Use the graph verification workflow to check the approved requirement closure and implementation correspondence before accepting proof reuse. [Configure optional runtimes](../../deploy/knowledge/tool-runtime-placement.md)

Rollout uses the normal COMMON release and project delivery. Update active toolkits to a graph-aware
release before publishing the optional graph schema. Existing snapshots without graph tables use
their existing schema. Adopt the graph initially on one product capability, then extend it to
released providers and consumer feedback. The current validator and impact query read the project
graph into memory. Define budgets for verification and graph size before expanding adoption.
Measure the number of affected obligations, stale results caught, replay success, review effort and
changes requiring rework under the same acceptance thresholds.
