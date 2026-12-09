# Product architecture and Lean obligations

Tags: product architecture, requirements, dependencies, Lean

Start with an independently reviewed requirement and a concrete observable result. Give them
stable IDs in the owning journal's requirement closure. Define the relevant inputs, observable
outputs, state and assumptions. Allocate the required behavior to the proposed architecture.
State module contracts with their preconditions and guarantees. Trace each guarantee to the
functions and dependencies that are meant to implement it.

| View | What it records | What it can establish |
| --- | --- | --- |
| Product architecture | Requirements, architecture root, modules, contracts, functions, calls, bugs and backlog | Ownership, declared dependency, scope and routes worth reviewing |
| Lean model | Approved input domain, required input classes, assumptions, function laws and composed guarantees | Logical derivability, feasible outcomes across the domain and a concrete negative control |
| Exact product revision | Source files and symbols, executable tests and product acceptance evidence | Observed behavior under the conditions actually exercised |
| Coordinating Git/Dolt journal | Approved requirement and proof inputs, exact product changes, capabilities, pinned consumers and evidence | Cross-product impact, provenance and evidence applicability |

A requirement is authoritative product intent. Its observable formulation is the theorem
conclusion. Do not declare the desired behavior as a Lean axiom. Express environmental premises
and accepted model correspondence as explicit assumptions. A source-level proposition such as
"the modeled transport copies the permit signal" describes the model until source review or an
implementation check connects it to the real transport at a specific commit.

## Product graph

The product and architecture roots organize the graph. Reaching a function from a root is
structural coverage. Each function belongs to one module and has a canonical source path and
symbol. Each module, its contracts and its functions identify the requirements they address.
Record cross-module calls together with the relevant module dependency. Use requirement
dependency edges where one requirement relies on another. Record a bug or backlog item against
the affected module, contract, function or requirement. A backlog item can also target a bug.
Containment and management edges are available to readers and stay outside logical premises.
Runtime call cycles, including recursion, and mutual module dependencies can appear in the
structural graph. Impact visits a node once. Logical prerequisites and proof judgments remain
acyclic.

| Relation | From | To |
| --- | --- | --- |
| declares | product | requirement |
| designed-as | product | architecture |
| allocates | requirement | architecture |
| decomposes-into | architecture | module |
| exposes-contract | module | module contract |
| contains-function | module | function |
| implements-contract | function | same module's contract |
| addresses | module, module contract or function | requirement |
| requires | requirement | prerequisite requirement |
| uses-module | module | upstream module |
| calls | function | callee |
| bug-in | bug | requirement, module, module contract or function |
| changes | backlog item | requirement, module, module contract, function or bug |

The trace query returns structural paths through the declared children and connected work items,
including a structural overview from the product root. Impact follows dependency and work-item
links and reports the explaining edges. The premises of the selected node's Lean judgments are a
separate result with the accepted assumptions and their rationale.

The product graph snapshot is appended with the exact product code under
`docs/development/graph/<plan-id>.json`. Version 2 fragments contain the reviewed topology,
including public titles, work item states, symbol locators and proof judgment links. The commit
check reads the exact staged Git blobs. The Workflow 3 source reader parses `.py` and `.pyw`
with Python's AST. It recognizes top-level functions, class-qualified methods, asynchronous
functions and an explicit top-level `__main__` guard. It blocks modeled files in other languages
until the kit has a qualified exact Git-blob symbol reader for that language. Changed production
files and changed declarations must be covered by the topology. Tests in `test/`, `tests/`,
`src/test/` or root `test_*.py`, and Markdown or reStructuredText in `docs/` or the root may
accompany implementation.
A removed function can retain a source locator that names its baseline declaration without a
current proof judgment. Source presence establishes a declaration link. Use review and tests
to check how it behaves. The wider topology can include planned functions
that have no submitted judgment in this plan. Use shareable titles for the product graph. Keep private reasoning
and evidence in the journal. Fragments retain their historical topology. Use the approved
topology at the selected product revision to review the current design. The model can contain
the wider topology, while its judgments and plan cover a selected set of requirement obligations.
Publish later revisions in new fragments and use the one associated with the current accepted
plan for the changed scope. This release keeps versioned design snapshots and does not
automatically consolidate overlapping slices into a single latest graph. The coordinating
Git/Dolt graph retains the exact source commit, reviewed plan, capability version, consumer pins
and evidence.

## Test nodes in Workflow 4

Declare each managed test in the product plan's `tests` list. Give it a stable
`id`, a source `locator` with a product-relative path and symbol, the architecture
function ID in `functions`, the requirement or module contract node in `target`,
the selected requirement `obligation` and the `efficacy.cases` that define its
observations. The selected requirement's proof dependencies must reach the target
and, through it, the tested function. Each selected obligation needs a test.

Version 3 of the product graph fragment adds a `tests` overlay alongside the
architecture topology. Its test nodes carry the obligation, exact source digests
and symbols for the test and implementation, the assertion locations and the
definition digest. The overlay edges refer to the same IDs as the topology.

| Relation | From | To |
| --- | --- | --- |
| declares-test | product | test |
| tests-function | test | function |
| verifies | test | requirement or module contract |

The source gate reads the exact staged blobs and checks the declared assertion
structure. This profile admits one Python test in each registered file in a
recognized test location (`test/`, `tests/`, `src/test/` or a root `test_*.py`).
It qualifies a direct call to one top-level Python function with integer inputs
and an integer observation. Register every changed test source in these locations.
Qualifying other test frameworks or observation types requires a corresponding
source and runner adapter.

Lean checks the modeled cases against the approved requirement and target. Each
case identifies an admissible input, an expected observation and a violating
observation. The runner executes the exact source test and replays it against
a controlled mutation of the exact implementation in a private snapshot. The
journal keeps that runtime evidence with the Lean result and the reviewed source
revision. The exercise covers its declared observations, modeled domain and controls.

## Lean derivation

A judgment binds a proposition to one requirement, module contract or function. Its premises
refer to named assumptions or other judgments. A requirement may use its linked module contracts
and prerequisite requirements. A module contract uses a judgment for an implementing function.
A function can use a judgment for a declared callee. The proof dependency graph is acyclic.
A dependency edge permits a premise. Lean checks whether the declared premise suffices and
reports which kernel axioms the accepted theorem uses.

Version 2 separates `inputParameters` and modeled outputs. Review the `domain.admissible`
predicate against the accepted requirement. For each required class, specify its input-only
`condition`, its expected `outcome` and a concrete input `witness`. Each obligation has
three types of Lean proof in the submission's `domains` object.

- `covers` proves that every admissible input belongs to at least one declared class.
- `reachable` proves that the supplied input for each class satisfies both the admissibility
  predicate and the class condition.
- `total` proves that for every admissible input in each class, there are outputs satisfying
  all modeled assumptions, the class outcome and the stated requirement.

Prove each local implication. AGPK generates a composition theorem that applies the checked
judgments in dependency order. It retains global environmental assumptions and the explicit
premises of the proof's transitive closure. The negative control also proves that one concrete
input from the approved domain and named class satisfies the global environment and every
transitive premise of the retained branches, while violating the requirement. An assumption
specific to a removed component can leave the negative control. Classify an assumption as
`environment` when it applies independently of which components are present, and as
`component` for a modeled component law.

Review input classes and their expected outcomes alongside the protected requirement before
approving the model. The proof establishes feasibility over the approved domain and derivability
under the specified assumptions. Separately check the correspondence between the formal
requirements, the program and representative runtime scenarios. A domain chosen without
reference to product intent can omit meaningful cases.

The checker supports `Bool`, `Nat` and `Int` parameters, a pinned Lean version, a proof
constant allowlist and a kernel axiom audit. New Workflow 3 plans require version 2 for both
model and proofs. The original version 1 rules are available with `verify --historical` to
reproduce an archived receipt. Workflow 2 retains its SMT checks.

## Example

The two-module [gateway model](../examples/product-architecture/gateway-model.json) declares
that sending a protected response implies authorization. The program owns the requirement
and architecture root. A function in the transport provides a signal law, from which its module
contract derives that sending implies a permit. The policy contract derives that a permit implies
authorization from a different function law. Lean composes these propositions. With the policy
guarantee removed, a concrete unauthorized request with its permit and send signals set proves
the weaker rule insufficient. The denied and permitted input classes cover both values of the
authorization input. Each class has a reachable witness and a proof of a valid response for
every member. An open bypass bug targets `send-response`. Its backlog item is visible in the graph.

Run from the kit checkout with a local binding file containing an absolute `path` to the Lean
executable and its lowercase SHA-256 under `sha256`. Native Lean runs through the host manager.

~~~text
python infrastructure/deploy/tools/architecture-model.py check infrastructure/deploy/examples/product-architecture/gateway-model.json
python infrastructure/deploy/tools/architecture-model.py trace infrastructure/deploy/examples/product-architecture/gateway-model.json send-response
python infrastructure/deploy/tools/architecture-model.py verify infrastructure/deploy/examples/product-architecture/gateway-model.json infrastructure/deploy/examples/product-architecture/gateway-proofs.json --lean-binding <local-binding.json>
~~~

`check` and `trace` perform structural checks. `check` emits the shareable `topology` object
for the plan and lists declared requirements outside the submitted proof scope. A successful
native `verify` emits `proved-model`, its obligation and domain audit and the same scope.
Use `context.py obligations` in the journal to inspect requirements with no declared obligation
and the freshness of evidence inputs by method. Each evidence record retains its own outcome.

## Enable a product

1. Put one executable binding per version in `toolchains/lean/<version>.json` under the
   [shared host state](resource-manager.md). A journal may bind a different trusted binary in
   `local/architecture-lean.json`. Set `path` and `sha256` from the installed executable. The
   binary must report the model's exact Lean version. Keep the binding local.
2. Register `"workflow": 3` in the owning journal's approved product enrollment alongside its
   required checks. Start the product normally. Independently review and save the requirement
   closure, SMT observable contract, relevant decisions, architecture graph and Lean claim
   model. Plan version 3 keeps the version 2 acceptance and SMT fields and adds the
   `architecture` object. Save the model before preparing the proof submission. Use the same
   approved requirement and obligation for each SMT contract and Lean claim pair.
3. Run `product-development.py plan` from the clean product base. It checks the condition
   and counterexample with Z3 and validates the Lean composition. Pending solver work waits
   in the host queue before design approval. The plan receipt pins the approved design,
   submitted terms, native Lean and checked propositions. A changed model or proof needs a new
   plan.
4. Implement the approved design, run the product graph command, and commit graph and code
   together. Run exact-revision implementation tests and the authorized product check when
   applicable. Finish and save the journal. An independent replay can run the native proof with
   the pinned Lean version and inputs on another host. Delivery checks the stored certificate,
   inputs, topology, source tree and exact journal snapshot.

~~~json
{
  "model": "knowledge/product-architecture/gateway-model.json",
  "proofs": "knowledge/product-architecture/gateway-proofs.json",
  "topology": {}
}
~~~

Replace the empty object with the topology printed by `architecture-model.py check`. Historical
v1 and v2 plans retain their original checks. See [product controls](product-controls.md) for the
implementation, product acceptance and save steps.
