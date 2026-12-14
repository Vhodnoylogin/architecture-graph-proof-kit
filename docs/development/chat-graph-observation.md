# Observe graph use during chat work

The primary model reads current development context before working on a product and
records the outcome in the graph after its final work action. Local models receive
bounded assignments and return artifacts. The supervisor compares observations
from the same project, chat and turn. It retains evidence identifiers and order
locally, with hashed chat and turn identifiers.

| Observation | Meaning |
| --- | --- |
| Completed graph context | AGPK supplied an overview from the immutable published generation in the prompt hook, or returned it in an explicit context query. The monitor records each channel and its ordering. Signal delivery says nothing about the model's comprehension. |
| Work activity | The client exposed an ordinary tool action or selected managed AGPK work. This is a checkpoint for ordering. Shell activity can include read-only diagnostics. The monitor makes no claim that a particular file changed. |
| Working graph outcome | After work, the chat registered a typed, scoped result in the journal's Dolt working graph. AGPK distinguishes a working result from a saved checkpoint, publication and formal acceptance. |
| Advisory finding | In a turn with observed work, no qualifying context preceded its first work action or no qualifying result followed its last work action. A different chat or turn cannot supply either event. A database or client visibility gap limits what can be established. |

A saved readback alone can identify an older result. The monitor reports
`writtenInTurn` only if it observed the insertion of the same graph row for
that product in that turn. A repeat request may confirm its persistence.
Missing insertion evidence, including turns recorded before the upgrade, leaves
`graph-write-not-observed-in-turn`. The query count includes later requests
while retaining the time of the first context after work.

The supervisor never changes tool permission or prevents the turn from ending.
An outage leaves the chat free to diagnose, edit, test or save locally. The
monitor stores no prompt, command, response or transcript text. The chat supplies
the technical result and its scope. The journal owns that working graph fact.
Saving and publishing it follow the existing versioned graph procedure. Formal
delivery continues to require the existing exact proof and acceptance evidence.

The prompt hook reads an already published generation for the bound product using local
files with a bounded read size. A project adapter may supply a fallback product from its
trusted local chat binding. With no binding the hook can select the only product
in the published project graph. A damaged binding, ambiguous product selection or
unavailable publication leaves the ordinary instructions available. The chat may
query explicitly. Monitor storage is independent of delivery.

[SMT][smt] checks reachability of a complete scoped turn and ordinary work
during a monitoring outage, exclusion of foreign and out-of-order evidence,
and independence of formal acceptance. [Lean][lean] checks a concrete complete
trace and the corresponding isolation, ordering and availability implications.
These models specify the policy. Client and native Dolt tests verify the actual
observations and storage behavior. A journal adopting this capability verifies
the same positive and negative cases on a copy of its actual routes and storage.

[smt]: ../../infrastructure/admin/knowledge/formal/unified-architecture/chat-graph-observation.smt2
[lean]: ../../infrastructure/admin/knowledge/formal/unified-architecture/ChatGraphObservation.lean
