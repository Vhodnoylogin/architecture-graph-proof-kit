# Advisory workflow release contract

Tags: architecture, verification, client adapters

The primary model decides how to handle the owner's request. It prepares the plan and instructions, assigns bounded work, reviews the results, and registers what the evidence supports. An explicit AGPK check reports missing inputs, a counterexample, or verified evidence for an exact scope. Research, repair, testing, and local Git checkpoints remain within ordinary client permissions.

| Case | Expected result |
| --- | --- |
| Ordinary tool call, with no plan or no readable journal | The adapter leaves the operation to native client permissions. The chat can diagnose, edit, test, or checkpoint a draft. |
| Explicit request to qualify a plan or an implementation | AGPK verifies its declared inputs and evidence. A missing, contradictory, or stale input remains a finding and cannot establish verified status. |
| Authorized, valid ordinary request to run a test | The project integration can queue the request while the test bench is busy. The scheduler owns dispatch and recovery of the shared resource. |
| Project-specific setting or procedure | It applies inside that project. A reproduced common defect requires a separately scoped and qualified change to AGPK. |
| Release source and its graph | Rebuilding from exact Git and Dolt pins recovers typed dependencies and their owners. Publication of a folded view preserves access to the original evidence. |

Replay `advisory-workflow.smt2` with the pinned SMT runner. Native Lean checks the role,
ordinary-work, exact-revision, and queue claims in `AdvisoryWorkflow.lean`. These models
state the contract. Tests separately check the actual adapters, queue and Git/Dolt graph.
The [source graph](architecture-graph.md) records stable IDs and reproducible source pins.
