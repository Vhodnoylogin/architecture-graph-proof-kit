# Product code architecture

Tags: архитектура, правила

## Owner's default across developments

Anchor product changes and refactors in the agreed observable behavior and the
[verification obligations](functional-specification.md) that establish it.

Use pure functions where practical and object-oriented code with encapsulation
where state and lifecycle are required. This is the owner's standing default for
all developments and chats, rather than a CLAW-specific design. Apply it to code
being developed or reviewed; it does not authorize sweeping unrelated products.

- Keep calculations, validation and transformations independent of engine,
  filesystem, network, UI and other external side effects. Pass the required
  inputs explicitly and return results. The same inputs must produce the same
  results; expose intentional sources such as time or randomness as dependencies.
- Keep external operations at explicit boundaries. A thin adapter reads external
  state, invokes the domain logic and applies its result. Share an authoritative
  calculation through an explicit dependency rather than duplicating formulas
  between a game/runtime component and a preview or other consumer.
- Encapsulate mutable state, resources and lifecycle in cohesive objects/modules.
  Keep invariants and ownership inside their responsible component; use narrow
  operations instead of exposing collections or fields for arbitrary mutation.
  Prefer explicit dependencies to hidden global state. OOP does not require a
  class for stateless calculations or an inheritance hierarchy for every adapter.
- After implementing the required behavior, review duplication, unused paths,
  unnecessary abstraction, excessive coupling and avoidable repeated work.
  Choose the smallest structure that makes ownership and dependencies clear;
  do not add frameworks or broad refactors solely to match a pattern.
- Preserve observable contracts while refactoring. Verify pure calculations with
  meaningful unit checks, and stateful integrations with the appropriate runtime
  checks. Treat performance concerns as hypotheses until supported by workload,
  measurements or a demonstrated algorithmic cost; report unmeasured limits.

## Authority

Direct owner instruction in CLAW chat
`01a10329-e504-75a0-8b3a-84809ee1844d`, 1 November 2026:
"Приведи его к архитектурному стандарту: чистые функции, где можно, и ООП с
инкапсуляцией. В принципе, такая архитектура - стандарт для всех наших
разработок, поэтому, пожалуйста, сохрани это как общее знание."
The same instruction requests an excess/efficiency review after completing the
new mechanisms. The operational bullets above state how to apply that default;
they are not claims that an existing product has passed such a review.
