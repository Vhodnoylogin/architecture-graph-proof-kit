# Managed workspaces

For managed W3/W4 products follow [workflow entry](workflow-entry.md) between start and implementation.

## Decisions

The owner selects a project and authorizes work. The lead model turns a request into
a plan, classifies outputs and evaluates evidence with independent critics.
A missing plan calls for planning. Inspection of existing evidence, recovery, local
commits and diagnostics remain available. The project owns storage policy. Source,
assets, product tests and their graph belong to the product. Cross-product knowledge
and assignments belong to the journal. An external manager can own a published
package. Record its stable locator, integrity and availability in the journal.
An external reference alone never authorizes disposal of a unique local file.

## Tools

Use `python infrastructure/deploy/tools/workspace.py --manifest <policy> --machine <binding>`
from an installed journal. Append options before the operation. The host registry is
local and stores one active route per project ID. Use globally distinct project IDs.

1. Initialize the package using the [start guide](../components/start.md). Declare
   a portable policy like the one below. Keep absolute paths and check hashes in a
   local binding. The journal and product paths must be independent Git checkouts.
   The native Dolt package still uses the journal parent's local directory.
   New journals receive a stable project-identity document and graph root.
   On upgrade preserve an existing graph. If none exists, run the project_module
   lay_journal generator on a reviewed staging copy and save and refresh before use.
2. Inspect `deploy`, then use `--apply deploy` to create missing managed directories.
   Register one effective client dispatcher and include checks for all relevant hooks,
   scripts, instructions, skills, service configs, agent profiles and graph bindings.
   Each check is a role, relative file, sha256 and optional contains list of exact
   text tokens. The token {root} expands to the machine root with forward slashes.
   Use `audit` and then `--apply activate`. Archive the activation receipt.
3. For substantive work use `--session <id> --task <id> --input start.json start`.
   The session defaults to CODEX_THREAD_ID. Example input
   `{"products":["app"],"objective":"Inspect the parser"}`. For journal-only work use
   an empty list. Read the returned context. Save the plan as a journal assignment
   with references to each affected product. Include [atomic tests](#tests-are-part-of-the-main-workflow) in the assignment. Resume the same task ID after interruption.
   Check status before restarting a process. Use resume with a reviewed plan to refresh source pins before the first checkpoint. Use `run` with input
   `{"argv":["python","-V"],"disk_bytes":1048576}` for a native command in the task
   directory. The command has no implicit shell. Use an absolute path for scripts.
4. Use `register` with `{"name":"build","category":"build","purpose":"test","recipe":"repeat test"}`.
   Name a file or directory relative to the task. Provide a reproducible recipe
   only if the result can actually be recreated. Use hold=true to retain a group until explicit cleanup. Classifications are in workspace_storage.py. Unknown or changed files
   require review and stay available. Cache readers and writers use cache_lease.
5. Supply a summary, one feature per affected product and explicitly routed files to
   `checkpoint`. Example `{"summary":"Parser regression reproduced","features":{"app":"parser"},"files":[{"from":"case.py","role":"app","to":"tests/case.py"}]}`.
   Register case.py as test first. The checkpoint uses create-only output paths,
   product snapshot observations, a scoped journal commit, graph refresh and readback.
   For existing source edits perform the normal product workflow first. Save drafts
   separately. Never stage someone else's changes. Reuse the identical request
   to resume. Product commits and journal commits are independently recoverable.
6. Inspect `end` and run `--apply end` with the same summary input for checkpoint
   and cleanup, or without input after checkpoint. Only phase done and a verified
   receipt mean completion. Report retained objects and the next action. A task with
   remaining unique files stays open. For interrupted cleanup after a graph change,
   use recheck to compare all remaining files, references and evidence before repeating
   end. A resource request takes name and role. Send the same values with release set
   to true when its user has stopped. Check `monitor` for the current session and the
   host operator report without a session for other pending work. Age never triggers cleanup or authorizes deletion. On interrupted removal
   a saved batch covers up to 256 names. Unconfirmed removals stay in the receipt.
   Applied end exits 2 for retained files. Inspect these files and reclassify them
   before retrying. A nonzero command exit is reported separately by run.
7. `fold` accepts releases oldest first, each with a release ID and facts.
   Each fact needs id, conclusion, origin, versions, requirements, dependencies,
   limits, sha256, status and availability. Mark activeProof and openIssue and supply
   protected IDs. A summary view retains provenance. Missing evidence needs recheck.
   Keep small, reviewed reference images in Git if useful. Removing a path in a later
   commit leaves its historical blobs. Large image sets can use external storage
   with digest and retrieval records. Set group to true in the fold input for one
   history per stable fact ID across older releases. No aggregate verdict is inferred.
   Each member retains its individual status. Never rewrite published history automatically.

Portable example

```json
{"version":1,"project":"demo","products":["app"],"cacheBytes":104857600,
 "paths":{"journal":"Book","app":"Repos/App","tmp":"Local/tmp","cache":"Local/cache",
 "recovery":"Local/recovery","state":"Local/tasks","tools":"Tools"},
 "requiredChecks":["client"],"retention":{"releases":3},
 "destinations":{"test":{"app":["tests"]},"knowledge":{"journal":["knowledge"]}}}
```

Machine example, with placeholders to resolve on the target computer

```json
{"version":1,"root":"<absolute root>","entrypoints":["client"],
 "checks":{"client":{"role":"tools","file":"dispatcher.py","sha256":"<exact digest>"}},
 "external":{},"services":{}}
```

## Upgrade, relocation and rollback

A version update uses the [package rehearsal](local-package.md). Keep the original
root, both releases, local files, ignored data, credentials and a full backup of
Git and native Dolt. Finish active tasks and pause writers. Confirm the original
route is active and preserve the rehearsal directory with its receipt hash.
Use a trusted candidate CLI outside both roots. No step starts periodic observation.

1. Prepare a separate, non-nested root with independent product checkouts, matching
   refs, draft layers and origins. Leave the journal and its sibling `local` absent.
   Supply the new policy and machine settings. Recompute hashes for the new tools.
2. Create a local request object with `originalMachine` and optionally
   `originalManifest` (the JSON objects themselves), `receipt` (absolute path to
   the rehearsal receipt) and `sha256` (its reviewed digest).
3. Preview and stage. The journal receives only the rehearsed lock change. The
   restore compares regular tracked, staged and untracked drafts, Dolt working
   and staged roots, and the rebuilt graph. Links and conflicting writes are
   unsupported. Staging regenerates project bindings and client files. It keeps
   only project ID, ID prefix and adapter selection from local path settings.
   Reconcile other local settings, custom hooks and external services explicitly.
   Ignored work, credentials, other local refs and prior receipts remain in the
   original root. Keep it available.

```text
python workspace.py --manifest next.json --machine machine.json --input request.json stage-upgrade
python workspace.py --manifest next.json --machine machine.json --input request.json --apply stage-upgrade
python workspace.py --manifest next.json --machine machine.json --apply deploy
python workspace.py --manifest next.json --machine machine.json audit
```

4. Add `"direction": "upgrade"` to the request, preview the switch, then add the
   returned `preview` value to that request and apply it.

```text
python workspace.py --manifest next.json --machine machine.json --input request.json switch
python workspace.py --manifest next.json --machine machine.json --input request.json --apply switch
```

5. Reopen the client at the selected root. Check client trust, first context,
   product readback and results per chat. The route change checks generated
   client arguments on disk. Running clients retain their own environment.
   For rollback use the same ordered roots and receipt with `"direction": "rollback"`
   and a fresh preview. If either journal advanced, preserve both and reconcile
   the edits before a fresh rehearsal. Never discard changes to fit an old receipt.
   After interrupted staging use a fresh destination. After interrupted switching
   repeat the exact apply request. The host route is authoritative. A committed
   switch can recover its acknowledgement without reapplying the change.
   The host keeps the previous and selected routes under `workspaces/switches`.

### Move a project to a different root without changing versions

Use the same ordered source and destination as above. Keep the original
root available until readback. Prepare independent product checkouts with
matching origins, refs, index and worktree, including untracked drafts.
Use a trusted launcher supporting relocation. Pass --relocate to
upgrade_rehearsal.py with --architecture pointing to the currently
installed pin. Use stage-relocation instead of stage-upgrade for both
preview and staging. Deploy and audit the destination. Switch with
direction relocate and a fresh preview. Reverse with direction rollback.
Neither journal HEAD nor the package lock may change. The same draft,
client and database checks apply. Keep ignored files, external managers,
credentials and machine settings under separate project control.
Reopen the client and verify context from the new root. Keep the source
until client trust and external data have been checked. No source deletion
or automatic upgrade is part of relocation.

From the development repository, run the isolated two-version acceptance with
a previous route-aware version that supports passive observation.

```text
python infrastructure/admin/tools/workspace_upgrade_selftest.py --previous-commit OLD --dolt DOLT --z3-python PYTHON --scratch-root SCRATCH --result FRESH_JSON
```

## Boundaries

The Lean file models abstract ownership, evidence and set insertion. It assumes correct
file identity, serialized writers and recovery scheduling. It does not establish those OS
properties. Use private directories with cooperative writers. The POSIX unlink sequence
cannot exclude a hostile process racing the final name lookup. Keep shared worktrees and
external managers outside task roots. Actual volume free space can change concurrently.
The CLI cannot see arbitrary external processes or undeclared client installations.


## Journal assignments

After start, use --input plan.json assignment to inspect and --apply to save the graph.
The input is a serialization. The journal graph contains the actual assignment, steps,
prerequisites, checks, product references and evidence links. The original instruction
reference is informational and grants no additional authority. Use distinct journal IDs.

```json
{"id":"investigate","title":"Investigate a parser","origin":"source message reference",
 "steps":[{"id":"inspect","title":"Study inputs","checks":{"scope-check":"Identify the consumer"}},
          {"id":"verify","title":"Test integration","requires":["inspect"],
           "products":["app"],"checks":{"parser-check":"Run parser tests"}}]}
```

Use no products for investigation before the target is known. To extend scope, register
a successor. Use sideOf for separate requests such as inventory or backup. Check the
original assignment again before stopping. Use graph-context @journal/investigate
to read the dependency order and outstanding checks. Set plan to investigate on a
subsequent start. Pass checks such as ["scope-check"] with the summary to checkpoint
only when that report actually addresses them. Omitting checks preserves partial work.
A recorded check means a lead linked a report available at this revision. It never
authorizes a release or substitutes for an independent test, proof or product review.


### Requirement review before implementation

The lead reads the graph context, selects relevant requirements and identifies
what the new request changes. Cite original sources in the assignment. Normalize
the scoped rules explicitly. The tool cannot infer omitted rules from prose.
Use a separate assignment for a different scope. Include this optional field
in the assignment input and inspect the preview before coding.

```json
{"reasoning":{
  "goals":["!watch"],
  "changes":[
    {"id":"session","op":"add","source":"scenario A","when":[],"then":"opened"},
    {"id":"absent","op":"add","source":"scenario A","when":[],"then":"no-request"},
    {"id":"old","op":"add","source":"previous policy","when":["opened"],"then":"watch"},
    {"id":"owner","op":"add","source":"owner instruction","when":["no-request"],"then":"!watch"}],
  "repair":[{"id":"manual","op":"refine","source":"lead proposal","prior":"old",
             "when":["opened","request"],"then":"watch"}]}}
```

An empty premise list is a declared assumption. Missing facts remain unknown.
Use ! for explicit opposition. Rule premises are conjunctive and independent
rules are alternatives. A cycle cannot support itself. The tool recomputes
reachability from active rules and reports missing premises, opposing facts,
contradictory goals and conflicts anywhere in scope. Even a supported goal
is conditional on the model. No result is approval, release evidence or a
restriction on saving, testing or investigation.

A refinement keeps the conclusion and narrows when it applies. Use replace for
a different rule. Use withdraw with id, prior and source only to retire a rule.
Keep revision IDs unique. Use a new assignment with reasoning.parent set to
{"id":"previous-assignment","sha256":"<sourceSha256 from previous result>"} to
replay its changes. The immutable journal source and graph must agree.
The before, proposed and hypothetical views evaluate the same goals.
Only changes are inherited, never speculative repairs. Review the full record
in knowledge/assignments and the assessment in graph-context. If inconsistent,
trace the sources and revise the premises or request a decision on conflicting
owner requirements. Independent checks and lead judgment are still required.
Keep the selected scope within 512 changes, 64 terms per list and 64 ancestors.

## Detached worktree leases

For independent checks configure a dedicated worktrees path and a positive worktreeLimit.
Supply worktree with one of the selected product IDs on start. Ordinary inspection
of a product or use of its installed architecture does not allocate an architecture
checkout. Use the returned checkout.path or AGPK_WORKTREE during run. Per repository,
the host queue owns a durable reservation per detached tree. At capacity the task
stays in starting with checkout.state waiting. Retry resume after release.
Use pool with a product ID for inventory, ownership, recovery reasons and the change
in unique logical bytes since the prior sample. The shared Git object store is separate.
Lease expiry alone cannot establish inactivity. Restore the original session and
inspect the index, drafts, Git operations and lease before reuse. Never reset a
checkout to make it reusable. Only a registered clean checkout on the same revision
can return to idle. Preserve work on other revisions in a named branch and verify
the transferred contents independently. Existing external worktrees are inventory
only. Creation interrupted before identity capture needs an operator review.
The task receipt references the checkout ID. Paths and session ownership stay local.

## Git and Dolt transport

A journal can use a single direct HTTPS or SSH Git origin. A separate local bare
origin is useful for air-gapped operation, offline rehearsal or mirroring.
A linked Git worktree still depends on its common directory. A bare mirror is not
a substitute for a standalone clone with the correct project branch and Dolt ref.
Use save.py --local-only offline and save.py --push only when publication is requested.
The native checkpoint is published and read back before the Git pointer. An interruption
may leave an unreferenced native checkpoint. Reconcile remote state and retry the
normal save. Do not claim transactional publication of both refs by this route.

After moving the storage, preserve original data and configure the reviewed Git origin.
Run transport without --apply to compare it to the native remote. For a clean direct
Dolt project pass an input object with anchor set to the independently inspected
remote project branch SHA, then use --apply transport. The tool checks ancestry
and clones that branch's exact Dolt checkpoint into temporary storage before changing
local remote metadata. It does not push. On failure inspect local/recovery/transport,
the two remote refs and both local heads. Restore the old Git origin and repeat
against the previous verified branch for rollback. Preserve pending work first.
The same project ID, product pins and Git/Dolt history remain necessary.

To retire a local product origin after an authorized publication, use promote with
product, repository (the existing agpk-local ID), and url. The preview is offline.
Apply compares the remote branch with the current commit before changing origin
and the machine binding. It preserves the stable graph ID and anchor. This is a
version 2 binding. Old clients need the saved version 1 file and original remote.
Keep the old repository until other branches, LFS, tags and worktrees have been
reviewed independently. No branch, history or source directory is removed.


## Shared local agents

Install each reviewed runtime and model once per machine, outside Git. The host
registry can live alongside the shared resource manager. For example, use
AGPK/local-agents/bindings/host.json under the local application data directory
and a versioned toolchains/lean directory. Keep absolute paths in machine.agents.host
and its reviewed digest in machine.agents.sha256. To override the packaged recipe
provide manifest.agents.recipe relative to the portable project journal and
manifest.agents.sha256. Roles, tool versions and content hashes are portable.
Only the machine binding maps them to physical files. Follow local-agents.md.

Use doctor to distinguish availability from execution. For an active task use
review with a request object following the local-agents.py run task schema.
Review associates each run with a task, product, immutable baseline and recipe.
It delegates proposal generation and Lean to the existing agent workflow, including
its normal checks for selected W4 plans. No generated code is executed. Read the
returned stage statuses. Repeating the request reads existing receipts and verifies
their hashes. Use "retry": "critic" next to "request" to resume an interrupted
or blocked critic with exactly the same task. The monitor shows this remedy
while the task is open. AGPK selects the recorded receipt in this task's
recovery area. The original researcher, Lean and developer records remain
attributed to their original executions. Only the critic runs again.
Use "retry": true for a new full attempt. A completed review that requests
changes needs a revised proposal. No retry is scheduled in the background.
Receipts stay under recovery/agent-runs. The checkpoint includes portable digests,
not weights or private machine paths. Review the exact proposed files independently
before applying them. A local ready verdict is still pending primary review.


## Recovery checks for concurrent work

An occupied pool returns starting and a repair hint. Inspect pool and resume the
same task when a lease becomes available. A released, unchanged detached checkout
can follow a descendant of its recorded commit using a normal Git switch.
The old base must be reachable and the task must own the reservation. Dirty,
ignored, hidden, locked or unrelated checkouts remain untouched. Recovery checks
the captured folder identity and revision before retrying an interrupted switch.
A new checkout interrupted before identity capture still needs inspection.

Use a fresh graph view after another writer saves. If Git committed a product
while the task receipt was being written, recovery verifies the immediate parent,
changed paths, file modes and expected bytes. Reconcile divergent work explicitly.
Keep the task workspace and all receipts until readback succeeds. Git and Dolt
checkpoints are separate writes. No claim of a distributed transaction is made.

During SQLite contention the host can temporarily save monitor events in
pending-activity. The recording excludes command lines, prompts and raw session
IDs. Each replay transaction consumes up to 256 eligible entries. Duplicate IDs
are ignored. A malformed record is retained with the .invalid suffix. Inspect
the project monitor's telemetry counts, verify free space and access to host
state, then repeat the read. Counts describe the shared host queue. If neither
the database nor the fallback folder can be written, monitoring can miss events.
A recorded context shows delivery. Only the work and its evidence can establish
whether an agent used that context correctly.

Concurrent checkpoint, assignment and end writers wait for the project writer
before reading the base revision. Waiting is bounded to seven minutes. Use a
client timeout that includes the queue and actual work. A timed out caller can
read status and repeat its original request. The queue never replays an operation
that failed after acquiring the lease. Projects have independent writer locks.

## Temporary inventory and capture retention

At start use the returned workspace under tmp. Register each created temporary
file or directory with register, naming its category, purpose and reproducible
recipe. A directory registration covers its current contents. Re-register after
a build changes them. Keep unknown files until classified. Do not infer ownership
from a filename or age. Keep runtime databases, originals and recovery separate.

For an activated project the client can resolve the current binding directly.
Use the project ID from the journal map and the current client session.

    python infrastructure/deploy/tools/workspace.py --project <id> temporary
    python infrastructure/deploy/tools/workspace.py --project <id> --apply temporary

When asked to list or clear temporary files, run temporary with the actual session
and no task filter. It finds task paths, groups, sizes, recipes and unclassified
files. Preview first. Use --apply temporary to retry deferred end cleanup on explicit request. This only finishes tasks with a verified journal result
and a prior end request. Resume cancels deferred cleanup. Active work with no end
request, other sessions, unclassified files and changed inputs are preserved.

For an explicit request covering the whole chat project, add --all-sessions.
Use the active project ID and current session. The client does not need other
session IDs. Never schedule maintenance from this command.

    python infrastructure/deploy/tools/workspace.py --project <id> --all-sessions temporary
    python infrastructure/deploy/tools/workspace.py --project <id> --all-sessions --apply temporary

The project preview lists task directories, group categories and registered
sizes. A live foreign task is counted from metadata only. Its command lines,
objectives and filenames stay private. Unowned entries are reported separately
and are never cleanup targets. An operator can consume only a deferred end
request bound to the exact task state. A previous boolean cleanup flag needs
a fresh end from its owner. Starting again, resuming or saving new state
invalidates the request. The worker checks the original report in Git against
the current graph, checks the owner's files and leases again under lock and
records the requesting operator digest separately from the owner. A busy or
unverifiable task is retained without holding up other tasks. A failed cleanup
already in progress is resumed by its original owner using recheck and end.
The local state directory and client identity are assumed trusted.
Ordinary end already clears eligible temporary files. Run monitor for orphan
directories. Never recursively purge tmp, a checkout or an external manager.

For centralized captures add a media path such as Media to the portable paths
before deployment. Use a private filesystem supporting hard links. The project
owns media/<project>/objects/<prefix>/<sha256>. Independent tasks reuse identical
bytes. Keep source textures and authored assets with their product. Register
screenshots or recordings as media and crash dumps as diagnostic. Include
captures in the checkpoint or end input, for example

    "captures": [{"from":"frames/result.png","releases":{"app":"1.2"}}]

The journal task report links the digest, filename, products, purpose and
release labels to the graph. Back up the private store separately. No binary
is added to Git by this path. Verify it before removing the temporary original.
For sensitive captures apply local access controls and exclude from publication.

Maintain projects/<project>/knowledge/retention.json in journal Git. Record
actual published releases oldest first per product. After saving the diagnosis
and checking open defects, active proofs and all consumers, the lead may record
a reviewed disposition for that task and digest. Example

    {"releases":{"app":["1.2","1.3","1.4","1.5"]},
     "reviewed":{"<task instance>":{"<sha256>":"released"}}}

Omit a decision or use hold while needed. Run media on request or during release review. Use --apply media for reviewed expired captures after the
preview. All consumers must be released and outside their own last three releases.
Reviewed diagnostics can be removed on request. No age triggers cleanup.
Configure retention.releases for media. Unknown releases, explicit graph references,
changes, links and incomplete tasks prevent deletion. Keep state/media-history
receipts. Missing and removed objects have distinct states. Historical reports
remain immutable. No scheduler is installed by these operations.


## Event policy

Do not create recurring jobs, expiry timers or reminder services by default.
Observe client events as they occur. Only the user's explicit instruction can
start a periodic watch. Registration, release changes, idle time and client
startup never schedule one. A hold survives elapsed time. Only requested
maintenance may release a deferred temporary group. The timeouts of running
commands bound their execution and never start another task. For mixed-version
updates quiesce older save clients that reclaim a live lock based on its age.

The same rule covers unconfirmed context pages, network availability and worker
ownership. Elapsed time cannot discard a delivery, restart observation, release
a live writer or schedule another attempt. A new start supersedes that session's
previous context. Confirmation releases its text. The optional watch loop is
entered only from the explicit watch command. A scan never resumes a stopped watch.

## Tests are part of the main workflow

Every test must be atomic. Give it one observable property, a fixture,
an expected result derived from a requirement, and a counterexample.
A failure must identify the property and input. Split independent facts
even when the same action produces them. Parameterize examples of one
property with distinct case IDs. A stateful sequence can share setup,
but give independent outcomes separate tests or named subtests.
Counting assertions cannot establish atomicity. A tuple or helper can
hide several unrelated claims. The critic checks the mapping and asks
the writer to split ambiguous cases. Keep unfinished work saveable.

The lead derives scope, typical inputs, boundaries and unsupported cases
during requirement analysis. Label additional environmental assumptions
explicitly. Missing or conflicting premises go back to analysis before
writing an oracle. Choose an independent writer after specifying the
observations. Run the implementation, challenge the oracle with a fault,
review the results and attach evidence to the original assignment.
Recording a result cannot grant acceptance.

For product changes, use workspace.py assignment with a tests list.
Give each entry a distinct ID and one outcome. AGPK derives the parent
digest from the pending assignment. For example:

```json
{"id":"limit","title":"Limit","origin":"Accept one through three",
 "steps":[{"id":"implement","title":"Implement","products":["app"],
           "checks":{"verify":"Compare against the approved interval"}}],
 "interval":{"input":"x","lower":1,"upper":3,"rejection":"unchanged","source":"goal"},
 "tests":[{"id":"limit-test","profile":"integer","setup":"New counter",
           "observe":"Read the decision","restore":"Discard the counter"}]}
```

For Boolean reasoning use inputs and outcome instead of profile.
Review the preview, copy testsSha256 into the same input and use --apply.
The lead performs this step. A single journal checkpoint stores the
assignment, derived contracts and case graph. The task retains the main
assignment. Use each returned contract.id and sha256 for test-vectors or
test-create. Submit stage check IDs with normal checkpoint evidence.
The parent shows testing progress and stays open while linked checks
are outstanding. For other domains specify atomic checks in steps and
document the independent derivation and limits. The automatic derivation
here covers Boolean and closed integer profiles. Research and inspection
can reuse existing evidence without inventing a product or a code plan.

### Existing Boolean assignments


Start a task with the relevant products. Save an assignment with product
references and reasoning as above. For example, let the two adopted rules
derive registered from explicit and !registered from !explicit. Neither
rule may derive explicit. Take the parent's sourceSha256 from the response.
Pass this input to workspace.py test-design with the usual task options.

```json
{"request":{"id":"registration-check","parent":{"id":"registration","sha256":"PARENT_DIGEST"},
"inputs":["explicit"],"outcome":"registered","setup":"Isolated host without a watcher",
"observe":"Read the watcher identity before any scan","restore":"Close the isolated host"}}
```

Compare the preview with the source and add its testDesign.sha256 to the
input as a top-level sha256. Use --apply to save the child in the journal.
The child becomes the task's working assignment. The parent keeps its
identity. Read graph-context @journal/registration and the child separately.
A later task can select either saved plan.

The lead chooses one to eight independent Boolean inputs, their experimental
meaning and one outcome. The tool enumerates signed inputs. A boundary joins
opposite decisive outcomes one input apart. It lists unused inputs, unknown
cases, contradictions and each case's rule support. A speculative repair
cannot supply a premise. Missing, contradictory or constant results leave
the design open. Correct the scope or save a successor with its own ID.

Review realizability, setup and isolation, the independent oracle, restoration
and a negative example before writing tests. Record each check with evidence.
Use workspace.py test-vectors with input
`{"assignment":"registration-check","sha256":"DESIGN_DIGEST"}` for the formal
data. This replays the child, its parent rules, graph and product commits.
Check reconsideredBy for alternative revisions before reuse. Export gives
data only. It neither generates code nor certifies the fixture, a proof or
a test run. Preserve the digest with the test and report the observations,
faults detected and limitations to its parent. For integer ranges use the next profile. Correlated inputs and sequential behavior
require separate models.

### Scalar integer interval

Give the owning assignment an interval instead of reasoning. This first
profile models a closed interval, a Boolean outcome and preservation of
observed state on rejection. Bounds and their neighbours must be exact JSON
integers within ±(2^53 − 1). A singleton is valid. Inverted bounds, floats,
Booleans and unnamed state behavior cannot determine an oracle here.

```json
{"id":"attempts","title":"Validate attempt count","origin":"interface contract",
 "steps":[{"id":"check-limit","title":"Check attempts","products":["app"],
           "checks":{"observe-limit":"Rejections preserve state"}}],
 "interval":{"input":"count","lower":1,"upper":3,"rejection":"unchanged",
             "source":"versioned interface contract, clause 4"}}
```

After saving the assignment use its returned sourceSha256. Always read the
saved digest because different writers can reorder JSON object fields.

```json
{"request":{"id":"attempt-tests","profile":"integer",
 "parent":{"id":"attempts","sha256":"PARENT_DIGEST"},
 "setup":"Create a fresh counter for each value",
 "observe":"Read Boolean acceptance and serialized counter bytes before and after",
 "restore":"Discard the isolated counter even when an assertion fails"}}
```

Preview and save via test-design as above. Pass the saved child's assignment
ID and testDesign.sha256 to test-vectors. The table contains each endpoint
and its two neighbours, with duplicates removed. It does not enumerate
the interior of a large interval. Inspect scenario feasibility and the
independence of the observer. Call test-code with the same inputs for
a Python unittest proposal. This checks the model on the actual cases using
the local Lean binding and rejects a deliberately false endpoint claim.
Read the proof and source digest in the task's testProposals at checkpoint.
Repeated generation retains changed proposal receipts in previousTestProposals.
The proposal is returned as data. Test generation never imports a fixture
or executes the proposed code. A missing Lean binding leaves scenario
inspection, journal work and ordinary source control available.

The lead must provide an independent interval_fixture.observe(value) that
isolates and restores each case and returns (accepted, before, after).
Acceptance must be an actual bool. Rejection requires byte snapshots with
the same contents. The adapter decides which state matters. The generated
test makes no claim about diagnostics or state outside those observations.
Review and run on the actual pinned implementation and negative controls.
Record the evidence before claiming coverage. A proof or an emitted test
is not an execution record.

Use a new assignment ID and distinct steps to revise a contract. Include
`"previous":{"id":"attempts","sha256":"PARENT_DIGEST"}` inside interval.
This is an explicit replacement for the same products and input. Independent
experiments omit previous. A replacement retains the old cases in the
journal, lists changed expectations separately from retired and new samples,
and marks the old test plan as historical. Select a saved replacement
explicitly when several exist. No timestamp or branch name chooses one.

Run test-history with the same ID and digest to inspect a saved table when
product commits have advanced. Compare changedProducts with the recorded
products before planning a successor. History verifies the source and
case graph using the original recorded inputs, returns savedCases and
never issues runnable vectors. It makes no claim that the product objects
are still available. An inconsistent revision link is reported against
the affected assignments. Restore the link from the saved previous field,
save the journal and refresh the graph. Do not infer the active range
from a title or a modification time.

A boundary sample cannot establish all possible outcomes. For example a
test of [1, 3] near the endpoints can miss an implementation accepting 5.
Calibrate the adapter separately with a deliberate write during rejection.
An observer which reports constant bytes can conceal actual state changes.

The export operation checks the journal before and after reading the scoped
product tips. A short project writer lease covers publication of the proposal.
The Lean process runs outside this lease. Re-read after an intervening change.
Results identify immutable revisions. An external writer can still change a
working tree after a successful check. Check the pins again before execution.

A change during export returns the machine-readable code
`test-inputs-changed` and status `stale` on stderr. Refresh the product and
journal context, then preview again. There is no need to discard the draft.
A client should use the code for recovery and display the detail to the lead.

### Independent author within the main workflow

Use the contract saved by assignment. For older assignments use test-design. Preserve the prompt as the source of the parent.
The lead extracts literal goals, reviews scope and prior decisions, and
records hypotheses separately. For new tests use workspace.py test-create
with the same task options and input as test-vectors plus creation.plan.
Keep the JSON packet in the assignment evidence. Inspect it before delegation.

Plan fields are prompt, axioms (goal ID to verbatim excerpt), distinct lead,
writer and critic IDs, products (IDs to commits), api, fixture, models and
facets. Use one named model per saved child. Include root (goal ID), profile
and the parent's interval or Boolean inputs, outcome, adopted rules, typical
assignment and basis. Integer midpoint is a sampling assumption. Include
observation, invalid, revision, integrity and concurrency under facets,
each with check or exclude and its justification. Supply creation.previous
and plan.parent (prior packet digest) for successors, plus plan.conceptChange
when roots change. Preserve the old packet and assess invalidated findings.
For a full example see the source repository docs/development/trial-plan.json
which exercises both models together via test_create.freeze.

Compare expected output with a counterexample. Specify strict types, error
effects, which state is observable and which event constitutes publication.
Keep private material and solution hints out of API and fixture descriptions.
Delegate the packet alone to the named fresh agent with no prior tests or
source access. A host can call test_create.dispatch with an isolated writer
callback. A host without delegation should preserve the pending packet.

Use test-return with creation, packet, writer and source (UTF-8 Python text).
Save its receipt. Execute trusted tests separately against the exact pins
and negative controls. Send creation, packet, receipt, source, critic and
findings to test-review. Findings map required IDs to status, test (Class.method),
fault, evidence and falsePass. Only detected findings with all fields count
toward reported coverage. Both commands reread the scoped assignment.
Save the review, evidence and uncovered cases to the parent through normal
journal checkpoint. Commands return JSON and do not grant acceptance.
The host verifies role identity, isolation, evidence and actual execution.

### Reviewed campaigns (v3)

Use creation.anchor to name the model copied from the saved Boolean or integer
child. Other models are lead proposals, never silently inherited theorems.
Set plan.version to 3. The machine profile has states, initial, ordered scalar
axes, guarded rules (from, when, to, observe), prior constraints in the same
format, a typical event list and its basis. Group correlated values into one
axis if some combinations cannot occur. Rejection is an explicit observation.
List spans in source order with quote, intent and models. An independent critic
reviews test_campaign.translation(plan) and returns assessment with translation
digest, critic and indexed reviews (status aligned, challenge). Resolve gaps
by revising the plan. Controls map each required ID to a trusted fault digest.
See docs/development/campaign.py in the source repository for a direct example.

Pass creation and the bound packet to test-author. It selects the pinned local
developer profile and sends only a fixed system instruction and the packet to
fresh tool-free inference. Inspect the text before running anything. Save the
source and evidence.receipt. For external writers, test-return records bytes
only. It does not attest isolation. A v3 review requires a trusted local runner.
Use test_create.follow_up(task, 'test-review', request, observe=runner) with
creation, packet, source, receipt and claims. The CLI does not import or run
a command named in a request. The runner must supply independent observations
from approved controls and verify its own inputs, without trusting the critic's
logs. See docs/development/campaign_controls.py for a project adapter. Keep
the report with the assignment. Missing controls remain open. Neither span
alignment nor a replayed assertion implies complete behavioral coverage.

### Existing client sessions after changing roots

Activation records managed status under the journal's sibling local directory.
A missing registry for a marked journal requires an audit and reactivation.
Unregistered legacy journals without a marker retain their original behavior.
Check the actual client working directory and hook target. A route switch
does not rewrite desktop chat metadata or grant trust. Reopen the destination
and compare the first prompt's journal, generation and product pin with the
destination before treating client cutover as complete. A stale managed
hook reports the mismatch without redirecting graph writes or denying
ordinary commands. Keep old drafts available for save and recovery.
Old custom launchers must adopt the managed adapter to get these checks.

### Verify existing Codex sessions

Use an operator-local JSON object with a clients map from session ID to
product ID or @journal/subject. Do not commit this file. For a new or
already reconciled installation pass it as --input to activate, optionally
with the previous activation under previous. Activation, upgrade, relocation and rollback inherit the
currently registered sessions when clients is omitted. To change the roster,
supply the complete replacement map in both preview and apply after staging.
An explicit empty object clears the roster. Check clientCount in the switch
preview. Reconcile removed subjects before switching. A new activation invalidates earlier observations.

Run python workspace.py --project PROJECT migration-status. Unconfigured
means no roster. The awaiting-prompts status means one or more sessions have no matching
prompt yet. Stale entries require a new graph read after reconciling pins.
Observed means each listed session's hook produced the expected context
from the selected root on a prompt with cwd. Session IDs are SHA-256
digests. A saved roster selects a subject when the session has no other
selection. It never redirects an old journal or transfers a private draft.
Confirm client trust, attached directory and actual delivery independently.

When the destination already contains newer work, compare both histories,
all refs, staged and unstaged files, untracked and ignored material and
Dolt positions first. Reconcile unique work without overwriting the target.
Activate the reconciled installation only after verifying its data and
routes. Use a separate empty staging location for a version change.
A legacy client needs the new adapter before it can report delivery.

For packages predating workspace.py use the candidate launcher outside
both roots. In originalMachine pin the installed hooks/cycle-client-hook.py
as the client check if that is the actual managed entrypoint. Use the new
workspace.py pin only in the target machine file. An unrelated custom
router still needs explicit reconciliation before adopting the new route.

### Check hard links before moving a project

Stop writers for the comparison and switch. Run this read-only operation from
the candidate launcher with destination bindings and a request containing
originalMachine and optionally originalManifest. It needs no active registry.

    python workspace.py --manifest next.json --machine machine.json --input request.json inspect-links

The result lists destination files with a matching volume and file identifier
in the original managed trees, including renamed files. Each destination lists all matching source names in sources.
The first sorted name is also available as source. The scan covers repositories including in-tree Git
metadata, sibling local state including Dolt, client files, managed state,
graph, worktrees, tools and declared internal check files. It rejects redirected
paths. External managers, external Git directories and arbitrary directories
outside this scope need separate review. Keep caches and media outside scanned
trees where intentional sharing is required.

Preserve both drafts. Restore affected repositories in fresh directories
using independent Git clones (--no-local for local sources), replay saved
changes and verify the index and file hashes. Restore databases through
their backup tools. Repeat inspect-links and the rehearsal before switching.
No file is split or deleted by this operation. Stage and switch check again.
This assumes reliable local file IDs and stable directories during each scan.

## Independent reports with native drafts

Start reads the published graph at the paired Git and Dolt checkpoint.
Unpublished rows may be staged or working. A pending merge still requires
recovery. Task context acquisition and journal publication share the project
writer lock. Computation between these operations remains concurrent.

When native drafts are present, a new task report can advance the journal
graph and its product pins without publishing those drafts. The temporary
commit index must reproduce the reviewed bytes and the precise graph delta.
Record the assigned checks with their assignment ID. Save arbitrary additional
journal files separately after reconciling the native drafts. Their authors
remain responsible for saving the rows. If the task has files or a checkout,
preserve it until cleanup can rule out references in unpublished data.
An empty task area may close immediately. After a concurrent change read
the new checkpoint before retrying the same task.
