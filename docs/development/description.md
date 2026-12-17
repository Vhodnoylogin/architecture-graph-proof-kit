# Description before implementation

Baseline ab0ba72. Request sha256 50df0e4bfe01b4fd678ee909090e614b47258f5df3de18980575c91d0f44f821.
Task product-description. The owner wants a reviewable product definition,
a derived implementation specification and a visible bound on each conclusion.

## Functional map and gap analysis before edits

Area | Existing path and transformation | Missing boundary or extension
---|---|---
Agent rules | components/start.md routes owner intent to workspace | plan text alone has no semantic acceptance
Model roles | adapters/codex/AGENTS.md assigns coordination, research, development and critique | distinguish author and reviewer claims, no identity proof
Tools | tool_roles.py maps capabilities to probes and tool_hub.py jobs | probes do not prove user intent
Concept | requirement_analysis.py interprets requirements for test design | preserve scope and assumptions separately
Backlogs | journal_assignment.py projects assignments into progress | distinguish defect and feature queues
Planning | workspace_task.start/resume takes text, primary_model_plan.prove binds proofs | need per-task reviewed inputs before code
Graph | product_architecture.py checks allocation, federated_graph.py joins pins | need request through implementation provenance
Tests | test_design.py derives cases, product_test_efficacy.py measures faults | no generic oracle for arbitrary products
Implementation | workflow_entry.py checks plans, workflow_client.completion selects regulated paths | add common scope check even for research
Acceptance | product_acceptance.py validates receipts, graph_mirror.probes trusts adapter reports | actually run a pinned interface
Floating | project_architecture.py reads project procedures | project supplies scenario and local binding
Journal | workspace_task.scope reads Git, Dolt and graph generation | replay immutable input history
Deployment | workspace_upgrade.py stages, switches and restores bindings | preserve existing tasks on adoption
Placement | workspace_layout.py resolves managed roots | portable events vs machine executables
Process | resource_manager.py queues local work, workspace_monitor.py reports | do not turn limited verification into readiness

## Decision and contract before code

Use a versioned journal subgraph per task and product. Prepare the document,
review the same digest, derive a specification on a clean base, save it before
work, then check exact changed paths, revision, test and real interface evidence.
Support research without code. Preserve prior attempts and invalidate dependent
results on revision. Keep independent workflow gates. Test a successful CLI run,
partial recovery, unrelated failures, stale reviews and path deviation.
Review one found late specifications and stale checks. Bind the baseline and
retain contradictions. Review two found self-reported field observations.
Use a local binding and inspect actual output. Independent model review checks
interpretation, never proves intent. Lean 4.29.1 docs/development/Description.lean
checks the verdict function only. It accepted the reachable cases and rejected
the extra example verdict true false true true = 1. Assumptions include honest
observation, complete declared scope and accurate classification of missing tools.

## Follow-up contract

Select a single graph layout per immutable Git tree. New products use Graph,
historical snapshots and fragments remain readable together, two roots are an
error. A layout move must retain all previous blob IDs. Deploy only into managed
existing products. The supervisor may retry SQLITE_BUSY during schema inspection
within the existing wait budget. Never replay consumer side effects or mask
other database failures. Report elapsed time separately from correctness.
