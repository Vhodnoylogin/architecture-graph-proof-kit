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
| Lean model | Explicit propositions, environmental assumptions, function laws and composed guarantees | Logical derivability under the specified premises and a concrete negative control |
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
| bug-in | bug | module or function |
| changes | backlog item | requirement, module, module contract, function or bug |

The trace query follows the dependency and work-item links around a selected node and reports
explanation edges. It separately lists the premises used by that node's Lean judgments, with the
assumptions and their rationale. Root containment alone has no impact-traversal semantics.

The product graph snapshot is appended with the exact product code under
`docs/development/graph/<plan-id>.json`. Version 2 fragments contain the reviewed topology,
including public titles, work item states, symbol locators and proof judgment links. The commit
check requires a regular Git blob for each modeled function's source locator. Review and test
that the symbol exists and behaves as modeled. The wider topology can include planned functions
that have no submitted judgment in this plan. Use shareable titles for the product graph. Keep private reasoning
and evidence in the journal. Fragments retain their historical topology. Use the approved
topology at the selected product revision to review the current design. The model can contain
the wider topology, while its judgments and plan cover a selected set of requirement obligations.
Publish later revisions in new fragments and use the one associated with the current accepted
plan for the changed scope. This release keeps versioned design snapshots and does not
automatically consolidate overlapping slices into a single latest graph. The coordinating
Git/Dolt graph retains the exact source commit, reviewed plan, capability version, consumer pins
and evidence.

## Lean derivation

A judgment binds a proposition to one requirement, module contract or function. Its premises
refer to named assumptions or other judgments. A requirement may use its linked module contracts
and prerequisite requirements. A module contract uses a judgment for an implementing function.
A function can use a judgment for a declared callee. The proof dependency graph is acyclic.
A dependency edge permits a premise. Lean checks whether the declared premise suffices and
reports which kernel axioms the accepted theorem uses.

Choose a concrete valuation of the model parameters and prove that the declared assumptions
hold together there. Prove each local implication, then check a generated composition theorem
for every planned requirement. The generated proof applies the kernel-checked judgments in
dependency order and starts from the explicit premises that its closure uses. The negative
control supplies a concrete valuation and an independent kernel-checked proof of the negation
of the requirement implication after dropping a contributing module guarantee. Review whether
the weakened setup corresponds to a meaningful design failure. Independently review the mapping
from owner's words to the formula and from model variables to the running program. Run the
prescribed checks of the implementation.

The version 1 model uses bounded predicates and proof terms in core Lean. It supports shared
`Bool`, `Nat` and `Int` parameters, a pinned Lean version, a proof constant allowlist and a
kernel axiom audit. An unproved, syntactically unsupported or unsuitable model blocks workflow 3
approval. Existing workflow 2 retains its original SMT path. Qualify richer domain models
before using them to support a formal status.

## Example

The two-module [gateway model](../examples/product-architecture/gateway-model.json) declares
that sending a protected response implies authorization. The program owns the requirement
and architecture root. A function in the transport provides a signal law, from which its module
contract derives that sending implies a permit. The policy contract derives that a permit implies
authorization from a different function law. Lean composes these propositions. With the policy
guarantee removed, a concrete unauthorized request with its permit and send signals set proves
the weaker rule insufficient. An open bypass bug targets `send-response`. Its backlog item is
visible in the graph and adds no logical assumption.

Run from the kit checkout with a local binding file containing an absolute `path` to the Lean
executable and its lowercase SHA-256 under `sha256`. Native Lean runs through the host manager.

~~~text
python infrastructure/deploy/tools/architecture-model.py check infrastructure/deploy/examples/product-architecture/gateway-model.json
python infrastructure/deploy/tools/architecture-model.py trace infrastructure/deploy/examples/product-architecture/gateway-model.json send-response
python infrastructure/deploy/tools/architecture-model.py verify infrastructure/deploy/examples/product-architecture/gateway-model.json infrastructure/deploy/examples/product-architecture/gateway-proofs.json --lean-binding <local-binding.json>
~~~

`check` and `trace` perform structural checks. `check` emits the shareable `topology` object
for the plan. A successful native `verify` emits `proved-model`. This example qualifies the
model.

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
