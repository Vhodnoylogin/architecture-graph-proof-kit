# Local development supervisor

The separate supervisor agent observes the coordinator and the local worker roles independently.
It applies fixed rules to local tool evidence and registered Git checkouts. It does not need a
language model. Product gates still validate the actual design, source graph and saved records.
The supervisor uses the same host state location as the [resource manager](resource-manager.md).

Installing the product gate enrolls its checkout for event-driven observation.
Sessions, product starts and enable never launch or restart a watcher. Use scan
for a single inspection. Only an explicit user request for ongoing monitoring
authorizes `architecture-supervisor.py watch --user-requested`. Never add this
flag from installation, chat hooks or recovery. Use `stop` to end a requested watch. Installation prepares the dedicated client hooks when the
journal has a configured Codex or Claude adapter. Adapter setup also prepares the hooks when restoring
an enrolled journal. Trust the generated hook definitions in the client and open a fresh chat in the
managed session root. Verify that a normal shell command runs and that an explicit AGPK
request responds in the selected client. AGPK reports `requires-client-trust` after the
install because writing a configuration file cannot establish that a client will load it.
Status reports event-driven when no live periodic watcher is present.
Protocol 6 records the explicit watch process and its start identity. A one-off
scan never claims that identity. A request from an older launcher without the
explicit flag fails before starting the loop. Upgrade all clients sharing the
host state together. Enrollment or the first enrolled session event asks old
protocols to stop at the next scan boundary, including pending starts. This is
a cooperative host-wide stop, never a process kill. Already requested protocol
6 watches continue. Only a new explicit watch clears stop under the singleton.
Check status after updating older clients. If a legacy process ignores stop,
close its old client before retrying. A still-running old installation can
otherwise issue a fresh launch using its own code.

For an existing checkout, rerun product gate installation with the updated kit to establish
the observation baseline and refresh the hook definitions.

```powershell
python infrastructure/deploy/tools/architecture-supervisor.py enable --journal <journal> --project <id> --adapter codex
python infrastructure/deploy/tools/product-gate.py install <product-id> --product-checkout <checkout>
python infrastructure/deploy/tools/architecture-supervisor.py status --journal <journal> --project <id>
```

`status` shows process health, registered products, observed stages and recent incidents.
Chat lifecycle events report supervisor health. Use the exact checkout's `start`
diagnostics for product findings and the project-wide status for a complete incident list.
`scan` accepts the same journal and project options and requests an immediate local inspection.
The continuous agent repeats the scan approximately every five seconds. On Windows it starts its
Git inspections without console windows. Its SQLite data and logs
stay in the shared local host state. It stores timestamps, states, exact evidence identifiers and
hashed client identifiers. Model messages, prompts, transcripts and tool input are discarded.
When the client exports no chat identifier to a tool process, the tool event is associated with
its checkout and product. Set `AGPK_CHAT_ID` in a chat-owned process environment to correlate
its events with an identical client session ID. Never set it globally.

The supervisor observes clean-baseline context, proof attempts, source graph preparation, the
exact staged tree validated by the commit gate, execution and queue receipts, reported product
acceptance, coordinating graph registration and the exact saved journal record. A checked
implementation needs a seal for its parent and staged tree. A passed `saved` observation identifies
the implementation and the journal Git revision that pins the Dolt checkpoint. For Workflow 4,
the report also flags missing test efficacy, missing primary-model review, and a review accepted
before the graph-verified test on the same revision.
The product gate verifies every required receipt independently of the monitor.

Sharing a [development branch](product-controls.md#development-branches-and-delivery-evidence)
such as `develop` produces no `saved` or `delivery-gate` observation for that destination.
The optional installed `developmentBranches` list narrows the default set. Every tag,
`main`, `master` and any branch outside an installed list require delivery checks. A passed
`delivery-gate` observation identifies the proposed tip, which can be the checked
implementation or its directly linked graph-only snapshot. The hook reports its decision
before Git transfers the refs. Confirm the actual destination separately.

### Graph activity in Codex

Prefer the shell command `python infrastructure/deploy/tools/graph-chat.py graph-context PRODUCT`
from the installed journal. Use the same entrypoint for graph-result, graph-activity, graph-origin
and graph-refresh. A zero exit and JSON payload report success. The older hook form below
intercepts the shell even on success. Read the returned payload in that case.

The report exposes contexts, results and pendingResults in addition to legacy fields.
Match each observation to its own context and product. A re-read cannot establish a write
from a different turn. A worker without a prompt can receive a pre-tool-hook overview.
No implicit inheritance is credited. An open turn can still have pending work.
Follow [managed workspaces](workspace.md) to save cross-product outcomes and release resources.

On Codex prompt submission, AGPK supplies the bound product’s published graph overview
with the model input. The primary model uses it to inspect the relevant facts before
development. With no chat binding, a single product in the published project graph
is unambiguous. If selection is ambiguous or the overview is unavailable, the model can
query it explicitly when available. It records meaningful outcomes before reporting
completion. Use these requests with real identifiers and a factual result.

```text
AGPK ["graph-context", "<product-id>"]
AGPK ["graph-context", "<product-id>", "<feature, requirement or task identifier>"]
AGPK ["graph-result", "<feature-or-product-id>", "<exact-product-commit>", "<one-line result>"]
AGPK ["graph-activity"]
```

The overview identifies the exact published generation and pins, with up to eight feature
IDs and eight requirement IDs. The prompt or optional search text ranks facts
inside the selected product. Exact identifiers take priority. The automatic
overview includes short titles when space permits. The context selector
stores no raw query or prompt in the monitor.
Use `graph-origin`, `graph-path` and
`graph-products` to follow the relevant details. A generation pointer by itself is no
evidence of context delivery. A private journal can also hold unpublished work.

`graph-result` writes a typed observation to the current journal’s Dolt working graph.
Use the product ID if its relevant feature exists only in the product repository or
the result concerns the product as a whole. Record results against the exact product
commit being described. The command reports `persistence: working` until the
observation is present in the journal’s Git-pinned Dolt snapshot. Review the Dolt
draft and use the normal scoped local save. An identical result request after saving
confirms the checkpoint. It also records the latest observation after the save command.
Use the established merge and refresh steps for the result to appear in the published
graph. Ordinary work and local Git checkpoints require no plan approval.

`graph-activity` reports recent turns for the current chat. For the whole project, run
`architecture-supervisor.py chat-activity --journal <source-journal> --project <id>`.
For a verification chat, the project adapter can provide the explicit
`@journal/<id>` subject as prompt context. Read its pinned links with
`AGPK ["graph-context", "@journal/<id>"]`. After a report and evidence node
have been saved and the graph refreshed, confirm them with
`AGPK ["graph-result", "@journal/<id>", "<journal-sha>", "@journal/<evidence>"]`.
This readback verifies the current Git revision, both source hashes and the
direct contains edge. It neither writes a product observation nor attributes
authorship. The monitor records the saved readback with writtenInTurn false.

The monitor records bounded identifiers and ordering, without storing prompts, command
lines or chat transcripts. Every ordinary shell and editor event counts toward
`workEvents`. After a result, a consecutive series of simple reads such as
`git status`, `git rev-parse HEAD` or `Get-Content -LiteralPath report.md` preserves
the observation and its original position. Edits, compound commands and unrecognised
operations remain potential work requiring another result. Findings never prevent
a command or turn completion.
The bound journal determines where an observation is written. The project-level report
aggregates by hashed chat and turn. A working graph observation does not grant formal
acceptance. When the database or event stream is unavailable, observations may be missing.
The monitor records `prompt-hook` when the hook supplied an overview and `explicit-query`
when the model ran the context command. `afterWorkEvents: 0` places the observation before
the first recorded work action. Prompt delivery does not measure model comprehension.
A saved readback can refer to an older record. The monitor reports `writtenInTurn`
only when it also observed the insertion in this turn for this product.
The finding `graph-write-not-observed-in-turn` can reflect a missing event.
An unavailable monitor leaves the execution receipt and ordinary work independent.
After an explicit stop, a request to continue can reopen the same readable private
worktrees even if the verifier marker needs repair. Formal operations still check
the full binding. Use `session-status` or `session-restore` to inspect retained work.
If an active selection was lost, the chat can issue
`AGPK ["session-rebind", productId, originalSourceCheckout]` while paused, using
the exact absolute source checkout. This copies only an existing, matching
session selection after reading both worktrees. Retry `session-save-stop` if
the original snapshot failed. Rebinding preserves the pause, existing files and
normal verification requirements. A standalone request to continue resumes work.
The first retained selection is published with its directory in one rename.
If the first selection crashed before recording a product, the usual lock
protocol reclaims the abandoned marker on lookup. A live writer keeps the
selection until it finishes. Never delete its lock to resume a session.

### Before the first source edit

On managed W3/W4 products use [workspace preflight](workflow-entry.md) before the first
implementation edit. The hook resolves the destination independently of the current subject.
Ordinary diagnostics, test preparation and local commits remain available. On legacy supervised
checkouts follow the session-specific start and plan route below. Upgrade to a managed workspace
for portable deferred verification.

Send an explicit AGPK request as the entire shell tool input. The hook executes
the requested AGPK operation directly and returns the result as the reason the transport
intercepted the shell invocation. Prepare a plan in the journal's `knowledge/product-plans/`
using the client's ordinary editor and keep the supporting material beside it.
Send a JSON array as the entire command, including its brackets and double quotes.

```text
AGPK ["products"]
AGPK ["agents-doctor"]
AGPK ["files", "<absolute-directory>"]
AGPK ["files-page", "<absolute-directory>", 0, 10, ""]
AGPK ["read", "<absolute-file>", 1, 120]
AGPK ["read-chunk", "<absolute-file>", 0, 600, ""]
AGPK ["start", "<product-id>", "<absolute-checkout>", "<task description>"]
AGPK ["context-page", "<product-id>", "<absolute-checkout>", "<delivery>", <page>, "<previous-page-sha256>"]
AGPK ["context-confirm", "<product-id>", "<absolute-checkout>", "<delivery>", "<final-page-sha256>"]
AGPK ["plan", "<product-id>", "<absolute-checkout>", "<plan-id>"]
```

For project operations use the [project adapter](../../admin/knowledge/project-extensions.md).
The extension owns the operation names, arguments, status lookup and recovery procedure.
Keep a returned request ID for reconciliation after a timeout.

For a Codex installation configured for primary-model W4, the coordinator owns preparation.
Use the owner's instruction from the current chat to select its target and establish the
workspace first. The operations below use the existing verified project authority.

1. Send `AGPK ["isolate", product, enrolledCheckout, exactUserQuote]`. Use the returned
   journal and checkout for the remaining requests and for plan drafts.
2. Send `start` on the returned checkout and follow each context page through confirmation.
3. Send `AGPK ["decision", product, sessionCheckout, planId, taskText, exactUserQuote]`.
   The returned decision ID binds the instruction to this task. If the plan needs new
   graph facts, write the scoped graph draft in the session's request directory and send
   `AGPK ["prepare-graph", product, sessionCheckout, planId, taskText, exactUserQuote, draftId]`.
4. Prepare the technical plan and worker instructions. Use the recorded decision ID and
   graph identifiers in the plan. Send `plan` and follow its result pages through confirmation.
5. Give the checked plan reference, worker inputs and task instructions to the configured
   local models with `agent-submit`. Poll `agent-job` and capture the reviewed run.
   Source edits and staging use the admitted checkout.

When continuing the same task after a later turn or journal save, use
`AGPK ["reassess", product, sessionCheckout, planId]` on the admitted plan if
its proof inputs still match. If a local package upgrade changes only the
verifier, use the same command with the existing checkout and plan ID. AGPK
checks the original package and saved receipt, compares the project inputs,
and reruns the positive and negative proofs using the installed package. The
record of this check binds the new verifier to the same plan. The product
index, working files and original local worker proposal can then continue
through the source graph, commit and test checks.

Once the implementation has a commit seal, keep the private verifier that
issued or rechecked that seal through the remaining tests and receipt capture.
When the source journal updates first, its hook routes the product's plan,
staging, commit, test and edit-admission checks to the private journal's pinned
runtime. The source journal still checks the bound chat and product paths.
Other checkouts can install a new package independently. If the private
verifier changes during this interval, its journal retains the previous
package and protected replay evidence for finishing the sealed delivery.

If the task or its technical inputs change, prepare a successor plan. For a
clean checkout use the following steps. If a private checkout already holds a
pending implementation, it can be revisited by selecting its original enrolled
source again. A second enrolled checkout of the same product at the required
baseline can supply a separate clean workspace in this chat.

1. Choose a new plan ID, confirm the new start context, and register the
   decision for that ID using the original direct user quotation from this
   chat. Reuse the existing graph facts that still apply.
2. Prepare the successor plan with the new ID and returned decision ID. Use
   the scoped `save` operation to commit the plan and any new proof inputs in
   this journal. Set the save manifest's `gitHead` to the current journal
   commit returned by the decision or graph operation.
3. Run `plan`, follow the result through confirmation, and bind the worker
   task to the resulting plan reference, journal Git/Dolt pair and product
   baseline. Submit the new task with `agent-submit` and poll its ticket. A change of verifier alone
   needs a fresh technical check; the original user decision supplies the
   authority for an unchanged task.

For a task spanning multiple products, `AGPK ["enrolled-products"]` lists the original
enrolled checkouts. Supply the product ID as a second array item to filter them. Each entry
shows whether the directory is present and the revision at registration. An absent directory
has a `recoveryRequest`. Send `isolate` with the intended product and its original checkout.
An enrolled Workflow 2 product gets its workspace through its saved product policy.
The selection changes after that workspace is ready. Repeating `isolate` for a previous
product returns its saved workspace, including its pending files. The selected product
and current user turn determine which start and plan can authorize an edit.

An existing product workspace can retain direct `origin` tracking refs whose commits
are in its recorded baseline history. The initial copy still starts with one local branch.
If the active binding cannot be verified, `AGPK ["session-status"]` reports the route error
and any saved checkpoint.

To recover an existing task draft from the original journal, send
`AGPK ["source-journal-read", absoluteFile, 0, 600, ""]` or
`AGPK ["source-journal-files", absoluteDirectory, 0, 10, ""]`. Both use the paged
reader below for the original project's files and local request directory. Review the
returned bytes in the current task before including them in its isolated plan.

If the original enrolled product contains pending implementation work, choose that checkout
as the source of `isolate`. Its clean Git baseline goes into the private checkout.
`AGPK ["source-product-status"]` lists visible pending paths; continue with the cursor
and snapshot digest when present. `AGPK ["source-product-read", relativePath]` reads a
file from that same original product. Continue with its offset and digest to read the
next page. The coordinator can include the needed changes in the current plan and
delegate their implementation in the isolated copy while the original draft stays intact.

The start response is a sequence of bounded pages. Read its
first page, then send each exact `nextRequest` as the next `AGPK` request, in order. The final
request confirms the last page. Pages carry their own SHA-256 and the SHA-256 of the complete
serialized result; concatenate `text` in page order to reconstruct it. A lost response can be
retried with the same request. Only after confirmation can this chat submit its plan. A new
start revokes its previous delivery and checked plan. The confirmation records delivery, not
that the model understood the content. It does not authorize a change by itself.

The `plan` response is also paged, even if short. Follow `result-page` requests and confirm its
last page with `result-confirm` before starting a plan-bound worker. The checked plan is tied to the same start
delivery; a newer start while proof is running requires a new proof. Other product operations
use `result-page` and `result-confirm` for large results. Some non-product responses instead explicitly report truncation;
do not treat them as complete. The `read` operation is line-limited and must not be used to
reconstruct long lines or a complete start result. For a separately selected UTF-8 file of up
to 16 MB, `read-chunk` returns up to 600 characters, the exact raw file SHA-256, a chunk hash,
and the next request; concatenate the returned text in order. If the file changes, restart at
offset zero. The hash identifies the bytes read and is not an authenticity signature.
For a complete scoped directory listing, `files-page` returns up to ten visible entry names,
a SHA-256 over the ordered listing and a next request. An observed listing change requires a
restart from offset zero. Hidden names remain outside this reader's scope; listings over
100,000 names or 16 MB are refused explicitly. Concurrent processes with the same account
permissions are not isolated by these checks.

For retry and continuation, each product/chat delivery is stored separately in local host
state with a maximum serialized payload of 4 MB. An unfinished delivery survives clock
changes and restarts. Confirmation discards its page text and retains a small receipt for
retries. A new start replaces the previous start for this product and session. Result
deliveries have separate tokens. Legacy expiry values are ignored. Neither start nor scan
opens other sessions' delivery stores. Unconfirmed result pages can remain on disk.
Backups, client logs and processes with access to the OS account may retain copies.

`agents-doctor` checks the workstation's configured local model roles independently. A
temporarily unavailable role remains visible without hiding the others; an incomplete doctor
result is not a completed model run or a substitute for its required evidence.

Product start does not scan optional search inputs and explicitly reports `optional_search_not_requested`.
The ordinary context search can instead report `optional_search_unavailable` when optional inputs
change repeatedly. Required maps,
selected goals and decisions retain their normal independent checks. Review the warning and use
targeted reads for any additional sources the task needs.

When supervisor state is absent, `start` can restore enrollment after verifying the exact
installed product binding, clean checkout, saved Git/Dolt graph, policy and package pin.
If an enrolled product directory has disappeared, use
`AGPK ["recover-checkout", product, missingEnrolledPath]` from the same chat.
The response identifies an existing clean checkout at that registered revision or a
fresh locked worktree created from local Git objects. Use the returned path with
`isolate`. A dirty original remains available to its current owner.
Missing package files can be restored from the exact locally pinned archive; changed files
are preserved and require reviewed recovery. If package state is absent, recovery looks only
in `local/releases` beside the journal and verifies the archive and its manifest. A missing
archive or unavailable core hook requires a trusted local recovery entrypoint. Recovery
does not approve a plan or admit source edits. Same-account writers and shared storage are
outside this process-level check.

An architecture operator can register an architecture source checkout for bounded
read-only diagnostics in `local/architecture-checkouts/<project-id>.json` beside the
journal. This local file is not writable through the managed editor. It contains
`{"version":1,"checkouts":{"<id>":{"path":"<absolute checkout>",
"common":"<absolute Git common directory>","origin":"<exact origin URL>"}}}`.
The operator verifies the identity before writing the file; the hook checks all three
bindings on each request. The guarded chat can then request:

```text
AGPK ["architecture", "status", "<id>"]
AGPK ["architecture", "diff", "<id>"]
AGPK ["architecture", "diff", "<id>", "<checkout-relative-path>"]
```

The commands do not admit arbitrary shell or writes. Architecture source changes remain
in the separately authorized source checkout, and product edit admission is unchanged.
The reader ignores system and user Git configuration, disables lazy fetching and optional
index locks, and refuses a checkout with configured external Git filters. The operator
must review such a checkout separately; the reader does not execute its filters.
Identity and registry are checked before and after the read. Concurrent processes with
the same OS permissions can still race these checks; use OS isolation where they are not trusted.

Use ordinary Git to checkpoint local work independently of AGPK. For a checked implementation,
stage the source, generate the product graph, stage its fragment and call the typed AGPK
`commit`. It checks the staged tree before committing. Plan admission for managed operations
closes when the baseline changes. The managed Workflow 4 test
and registration can proceed against the sealed implementation.

```text
AGPK ["stage", "<product-id>", "<absolute-checkout>", "<relative-file>", "..."]
AGPK ["graph", "<product-id>", "<absolute-checkout>"]
AGPK ["commit", "<product-id>", "<absolute-checkout>", "<message>"]
AGPK ["test", "<product-id>", "<absolute-checkout>", "<plan-id>", "<test-id>", "<evidence-id>"]
AGPK ["finish", "<product-id>", "<absolute-checkout>", "<change-id>"]
AGPK ["save", "<absolute-local-scope-manifest>", "<message>"]
```

To register an existing qualification for the exact clean product checkout:

```text
AGPK ["record-qualification", "<product-id>", "<absolute-checkout>", "<record-id>"]
```
This registers the record and its hashed evidence in the working graph.

### Build a local release candidate

An enrolled chat can prepare a ZIP without raw shell access. The deployment
maintains a recipe in `local/product-release-recipes/<project-id>.json` beside
the source journal. Its fixed `check` and `package` scripts are Python paths
relative to the product root. The packer receives its private output directory
as the final argument. A recipe may also list named, existing archive files.

```json
{
  "version": 1,
  "products": {
    "my-product": {
      "build": {
        "kind": "offline-python-zip",
        "check": {"script": "tests/test_package.py", "args": []},
        "package": {"script": "tools/package.py", "args": []}
      },
      "archives": {
        "candidate": {"path": "<absolute direct archive path>", "sha256": "<expected SHA-256>"}
      }
    }
  }
}
```

After confirming the ordinary start context, read the recipe and review the
exact clean checkout. Use the three values returned by `release-info` together
with the direct user's task quotation. The coordinator's review records the
checkout, Git commit, materialized file digest, recipe, chat and observed turn.

```text
AGPK ["release-info", product, checkout]
AGPK ["release-review", product, checkout, sourceCommit, inputSha256, recipeSha256, exactUserQuote]
AGPK ["release-build", product, checkout, reviewId]
AGPK ["release-verify", product, checkout, archiveName]
```

The host runs the package check on a disposable writable copy. After it passes,
the named packer reads a fresh read-only snapshot in a separate namespace.
Both procedures use Ubuntu WSL on Windows or native Linux with bubblewrap,
Python 3 and GNU timeout. The result includes the local ZIP path under
`local/product-candidates/<project>/<product>/<review-id>/`, its digest, byte
count, member count and recorded check. A repeat returns the verified artifact.
A new committed packer can use the same recipe after a new checkout review.
For externally prepared archives, `release-verify` checks their bytes against
a named deployment pin and reports `sourceCommit: null`.

The typed test runs the graph-declared command and its controls. Product-specific
acceptance or older workflows with an arbitrary test command use their separately
authorized execution procedure.

Keep local chat inputs and scoped save manifests in
`local/agpk-requests/<project-id>/` beside the journal. Only that directory is writable
to the native editor under `local/`. Place the workstation's approved model
`host.json` and optional `recipe.json` in `local/agpk-agent-profile/`. These bindings
are local deployment inputs. Workflow 4 runs use the existing resource manager and
write artifacts to `local/agpk-agent-runs/<project-id>/`. When a committed source file
exceeds the worker's context budget, the coordinating chat can assign exact line ranges
with `sourceSlices` in the local task. Include all changed product paths in the same proposal
for final review. See [worker task format and limits](local-agents.md#run-and-review).

For development in an isolated chat, submit the approved task from that chat.
The returned ticket survives a prompt ending, a lost acknowledgement, and an
upgrade of the shared journal while the private verifier stays pinned. Poll the
same ticket until it reaches a terminal state. A running ticket can report the
current model or Lean stage. Use the returned task and run IDs for normal capture
when the status is `pending-review`. The selected private package runs the local
models and checks their receipt, while the shared journal manages the ticket.

```text
AGPK ["agent-submit", "<product-id>", "<absolute-checkout>", "<local-task-id>"]
AGPK ["agent-job", "<product-id>", "<absolute-checkout>", "<ticket>"]
AGPK ["agent-retry", "<product-id>", "<absolute-checkout>", "<ticket>", 1]
```

Repeat submit after a lost response to recover the same ticket. The task,
private verifier, host profile, recipe and all three model bindings determine
its identity. A changed private plan or baseline requires its current task.
After restoring the original approved selection, retry its ticket to repeat the
private admission check from the beginning. A stale ticket can be retried after
its original route, verifier, checkout baseline, approved plan and Git/Dolt pair
are verified together. A Git read failure leaves the operation recoverable.
If the worker already verified its terminal receipt and a later read failed before
publication, polling checks the original route, private pin, selected plan, Git/Dolt
pair and stop epoch again. It publishes the existing receipt for the same attempt
only after its digests match. No model call is needed for this recovery.
After an interrupted or failed attempt, inspect its diagnostic and retry with
the observed attempt number. Replaying that request returns the ensuing attempt.
An owner stop cancels active work. Polling remains available while paused.
Running, interrupted and failed attempts grant no edit or release authority.
The synchronous worker entry point and normal review operations also remain available.

```text
AGPK ["agent-run", "<product-id>", "<absolute-checkout>", "<local-task-id>"]
AGPK ["agent-capture", "<product-id>", "<absolute-checkout>", "<local-task-id>", "<run-id>"]
AGPK ["agent-compose", "<product-id>", "<absolute-checkout>", "<composition-manifest-id>"]
AGPK ["review-request", "<product-id>", "<absolute-checkout>", "<change-id>", "<local-task-id>", "<run-id>", "<reviewer-id>", "<model>"]
AGPK ["review-complete", "<product-id>", "<absolute-checkout>", "<change-id>", "<local-task-id>", "<run-id>", "<evidence-id>"]
```

Give the actual independent agent the generated `<change-id>-request.json` and place
its response in `<change-id>-response.json` in the project's local request directory.
For large changes the coordinating chat can split work into bounded local jobs under its selected
plan. After each local critic approves its part, combine the run IDs through `agent-compose`.
Use the returned task and ID in both primary-review operations. See
[composing local proposals](local-agents.md#compose-large-changes).

This gate operates on the supported client calls. An admitted shell retains the
client's OS permissions. Same-account terminals, unsupported tools and input to commands
already launched are outside this gate. Isolate the product checkout at OS level where
those paths must be excluded. Before marking a deployed client guarded, verify actual
hook delivery. Periodic Git inspection finds out-of-band changes visible in the checkout,
even when the agent did not run an AGPK command. The scanner inspects at most 100 changes from its
enrollment baseline and reports an explicit history gap beyond that limit. Review older revisions
against their saved evidence. This supervision has the authority and visibility of the local
account and the instrumented client. A transient change reverted between scans or a modified hook
can evade observation. Unregistered or untrusted clients supply no chat events.

For controlled teardown of an isolated test, run `architecture-supervisor.py stop --host-state
<isolated-directory>` and wait for that process to exit before deleting the test directory.
By default this command stops the shared account-wide supervisor until the next enrolled client
or product requests it. Reports are local operational evidence. Save durable, reviewed project
facts through the existing journal workflow.

Client hook input uses UTF-8 JSON independently of the Windows text code page. Invalid input
keeps the protected edit denied; it is not evidence of an accepted event.

## Workflow 2 in a registered session

Use the checkout returned by `isolate` for subsequent requests. Complete every
`start` page and its confirmation before recording the current task. The primary
chat supplies the plan identifier, its task description and a direct user quote.

```text
AGPK ["task-w2", product, checkout, planId, taskDescription, exactUserQuote]
```

Include the returned decision ID in the Workflow 2 plan. Place the selected
project procedures under `knowledge/product-procedures/<id>.json` and list the
descriptors in the plan model's evidence. For native procedures, the bounded
`native-toolchain` request reads the installed x64 MSVC compiler and linker
digests before proof. A version 2 native descriptor identifies its product,
stage, fixed runner kind, runner file SHA-256 digests and toolchain. For Python
unittest procedures, select modules and pin their file digests, including the
checkout-relative test directory when applicable. Acceptance descriptors also
identify the scenario and criteria of the plan.

After confirming the proved plan, implement, stage, graph and commit through
the regular product operations. Select a test and the required acceptance
procedure using their proved descriptor IDs.

```text
AGPK ["test", product, checkout, planId, testProcedureId, testEvidenceId]
AGPK ["review-procedure", product, checkout, planId, acceptanceProcedureId, testEvidenceId, reviewId, rationale]
AGPK ["acceptance", product, checkout, planId, acceptanceProcedureId, testEvidenceId, acceptanceEvidenceId]
```

If the user adds a new instruction, assess its effect on the current task.
For a continuation, record the reasoning with
`AGPK ["reassess-w2", product, checkout, planId, rationale]`. A changed task
gets a new task and plan identifier. Each procedure runs on the exact saved
product tree. Local LFS content must match the object size and SHA-256 recorded
in Git.

## Stop and reopen the same work

A direct owner request such as “пожалуйста, сохрани текущую работу и остановись”
records a pause and attempts the bounded checkpoint at prompt submission. Give
the resulting checkpoint status and end the turn. Retry an incomplete scan using
`AGPK ["session-save-stop"]`. An example quoted inside a design request leaves
the chat active.

The checkpoint reads the private journal and product worktrees, including staged
bytes, unstaged changes, new paths and deletions. It reports an incomplete scan
if a path changes during capture or a resource limit is reached. The original
worktrees stay in place in either case. Pending paths remain available through
`AGPK ["session-status"]`. The startup recovery notice appears for a paused chat
or an unavailable worktree.
Continue from those paths after a direct request to resume. `AGPK ["session-restore"]`
extracts the verified backup into a fresh directory when a copy must be reconstructed.
An interrupted session may have pending files even if no checkpoint finished. Keep
the existing worktree and Git index when resuming. The plan governs managed AGPK
execution and formal acceptance. The checkpoint reads the original session binding without current
edit admission and copies no files from another session.
