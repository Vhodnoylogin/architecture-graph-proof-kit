# Journal lock ownership at local worker admission

A product trace reached the local worker with a passed Workflow 4 plan. Before
model execution, `agent_review.verify_plan_before_run` acquired the journal
save lock, then asked `product_plan.check_scope` to verify a primary receipt.
At the product baseline, this calls `primary_model_plan.check_scope` and
`experimental_split_plan.prepare`. The latter acquires the same lock while
the first caller is waiting for it. A longer timeout leaves this cycle intact.

For a primary receipt, the snapshot collector owns the single acquisition.
For an ordinary Workflow 4 receipt, its caller holds the lock while reading
the graph and validating scope. The worker dispatch consumes the selected
plan, its receipt and baseline after validation. The read uses the journal
writer's existing OS lock. On failure or success the acquiring scope releases
it before inference. Another process can subsequently save independently.

The SMT model checks progress of both routes without a competing writer, a
writer finishing before a blocked collector proceeds, and exclusion of saves
during collection. A worker can start after an unrelated save has acquired
the released lock. The counterexample reinstates the former outer acquisition
for the primary route and reaches a state with neither a worker nor a save
transition. Denial for changed inputs is a separate terminal transition.

The Lean model executes these acquisition, read, release and dispatch traces,
including the former nested acquisition. Both models assume the same lock
identity and readable, stable inputs for successful dispatch. Neither scheduler
fairness nor model readiness follows from these assumptions. The runtime
regression must exercise the actual worker entry point at the sealed baseline,
and separately show that a competing writer still needs the OS lock.
