# Chat preparation and progress

The coordinator records the
user's task and prepares its graph, technical plan and local worker instructions.
Decision registration takes place in its verified session workspace after start
confirmation. The technical proof can then consume the decision. Delegation consumes
the delivered proof. Other chats retain their own workspace and progress.

The finite SMT model in `chat-preparation.smt2` checks initiation, preservation,
enabled progress and strict increase of the completed facts. It models a fixed task
epoch, an enabled trusted route, a usable checkout, available dependencies, a valid
task and a coordinator that requests the enabled operations. Progress includes preparing
new graph facts or selecting an existing technical scope. Each page delivery is one
abstract confirmation. Code updates, solver failures, disk availability, client delivery,
local-model execution and game scheduling require separate implementation checks.

The negative control makes decision registration depend on plan delivery. A reachable
state then has both a drafted plan and an unrecorded decision, with every remaining
operation disabled. The runtime regression checks target the operation that creates
each prerequisite and the exact workspace where its result is consumed.

A multi-product chat selects its next enrolled checkout by its original identity.
Each selection keeps its own journal, pending changes, plan and product checkout.
A failed switch leaves the previous selection usable. The model checks that a pending
plan on one product cannot prevent starting another or authorize code on that product.
An enrolled Workflow 2 product can prepare its private checkout from the saved product
policy while Workflow 4 remains disabled. Both workflows still require an exact enrolled
checkout and a direct user instruction for selection.
The W2 model also checks that each incomplete test and acceptance sequence has a next
step. A continuation before the receipt can be assessed against the current start and
baseline. A later reassessment checks the existing proof against the current inputs.
