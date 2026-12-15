# Local agent roles

The coordinator gives a bounded task to three workers and reviews their result.
It chooses the source files, immutable Git baseline, Lean proposition, negative control,
permitted text changes, graph scope and acceptance criteria. The worker contract fixes those
inputs and output shapes. A deployment recipe selects models and an independent local binding
chooses the runtime, resource requirements and effort mapping for one PC.

| Role | Task | Result |
| --- | --- | --- |
| Researcher | Propose a Lean proof term and typed graph nodes and edges | Proof candidate, graph proposal and assumptions |
| Developer | Propose replacements for the permitted files or assigned line ranges after the Lean gate | Complete files, original hashes and proposed hashes |
| Critic | Review the exact proposed text against the source, task and proof scope | A review verdict and concrete findings |
| Coordinator | Review the artifacts, test the implementation and resolve graph impact | Project disposition and evidence through normal AGPK save |

The default pilot recipe selects Goedel-Prover-V2-8B for research, Qwen4-35B-A3B for development
and Muse Glimmer 30B for critique. A recipe can select another qualified model for any role. A
missing artifact, unsupported effort, insufficient resource or rejected proof blocks the run.
No network inference is configured. Each process serves a single model on loopback for the call,
has no worker shell, and releases its GPU allocation before the next role. Files in the Git
snapshot and model responses are treated as task data. An explicit, trusted coordinator selects
the inputs, toolchain, approved theorem and the authorized changes.

## Install or move to another machine

1. Install the AGPK package as usual. Recover the journal's pinned Git/Dolt pair. A captured run
   contains its original recipe and runtime provenance. To reproduce it, extract its
   execution.recipe into a new JSON file. Use the default recipe for the first deployment.
2. Create an ordinary local model directory outside Git. Run
   local-agents.py plan-install --directory <directory> with --recipe <recipe.json> when
   restoring a recorded recipe. The command reports the host CPU, available RAM and NVIDIA VRAM
   if visible, required model disk space, the exact HTTPS weight files and hashes, and the runtime
   sources. This pilot needs about 50.2 GiB for the weights plus space for runtimes and files in
   transfer. Prepare the planned binding from the recorded requirements and repeat the command
   with --host <host.json> to validate RAM, VRAM and platform before downloading.
   Download the exact files and verify SHA-256. Keep all Qwen shards in one directory.
3. Choose a native llama.cpp build supporting the same GGUF and chat templates. The recipe lists
   Windows Vulkan and CUDA 12.4 archives. When using CUDA, extract both archives into the same
   runtime directory. Pin llama-server and its bundled adjacent libraries in the binding. Install the recipe's
   official Lean distribution, keeping its core library next to the executable. Set local
   placement and resource estimates. The first GPU probe can use an 8192-token context and a single
   worker. The Qwen profile on a 24 GB GPU may need CPU MoE placement and lazy load. Use shorter
   context or partial offload when qualification reports a memory limit.
4. Put the local binding files alongside one host.json outside Git. Run local-agents.py doctor
   --host <host.json> [--recipe <recipe.json>]. It verifies the bound model and runtime files,
   reports hardware and verifies Lean's version command. A bounded live run on a disposable
   fixture qualifies each role on this exact configuration. Record a new binding and qualification
   when hardware, operating system, placement, weights or runtime changes. If the original recipe
   cannot run on this host, keep that historical recipe and approve a replacement separately.

Doctor reports each role independently. If a binding, artifact or current resource check fails,
the affected role reports its reason, the overall result is `incomplete` and the command exits 1.
This diagnostic does not run inference or complete any workflow stage. Do not lower a resource
requirement merely to pass the check; qualify the exact alternative placement before selecting it.

The host file has version 1, a lean object with path and sha256, and bindings with researcher,
developer and critic keys pointing to the three absolute binding JSON paths. Each binding has
version 1, a profile ID, and these sections:

- model names id, artifactRepository, revision, quantization and weights. A weight is an
  absolute path and sha256, in the order listed in the recipe.
- runtime identifies kind llama.cpp, a build version such as b13056, an executable with path and
  sha256, and libraries mapping adjacent native libraries to their hashes.
- placement gives contextTokens and gpuLayers and optionally cpuMoeLayers, threads, fit,
  startupSeconds, device, systemMessage, flashAttention, lazyMode and cache settings.
- requirements declares os (Windows, Linux or Darwin), machine, ramMiB, vramMiB and diskMiB.
  Use the requirements of the machine placement being qualified.
- efforts maps default and the requested effort to documented native controls. Qwen can request
  reasoningEffort low. Muse can request chatTemplateKwargs.reasoning_strength low. Goedel
  uses the default template or an independently pinned local template. A successful HTTP request
  records the supplied controls. It does not measure how hard the model reasoned.

## Run and review

Use Python 3.12 on the workstation. Call the following from the kit or installed package checkout:

    python infrastructure/deploy/tools/local-agents.py run --task task.json --checkout <product> --runs <outside-git> --host <host.json>

For larger inputs, the coordinator can select source windows at the task's Git baseline.
Put each file in `inputs` or `allowedChanges` and add an optional field to the same version 1 task:

    "sourceSlices": {"src/handler.py": [[19, 21], [114, 135]]}

Each pair contains the first and last line, inclusive, starting at one. Select up to 16
sorted, disjoint ranges per file. Include enough neighboring source to interpret the change.
The windows are numbered starting at one. An edited part replaces its exact original text,
including its line endings. In sliced tasks, the developer returns
`{"edits":[{"path":"src/handler.py","part":1,"content":"..."}],"rationale":"..."}`.
Part zero replaces an unsliced allowed file or creates a new one. The allowed paths must
cover all code and tests that will appear in the final reviewed product change.

AGPK reads original bytes from Git, pins the full blob identity and SHA-256, and copies the
selected lines into each model request. Select windows small enough for both the original
text and the developer's answer to reach the critic. Each serialized user message has a
24,000-byte limit for this task format. The model binding's token and time limits also apply.
The run retains up to 192,000 original bytes across sliced files and checks the 256 KiB
encoded limit for each captured artifact. The critic sees every proposed replacement with
the corresponding original parts and full-file hashes. Capture independently reconstructs
the complete proposal. Final product review checks both file hashes against the actual Git
change. The original whole-file task and response formats remain supported.

The task is a JSON object with version 1, id, product, objective, baseline (a full Git SHA),
inputs (tracked UTF-8 file paths), allowedChanges (explicit text paths), graphScope (allowed
node ID to kind mapping) and lean. Add observable acceptance criteria, and list requiredEdges
when the task has known graph links it must propose. Example proof policy:

    {
      "target": "∀ p q : Prop, p → q → p ∧ q",
      "negativeTarget": "∀ p q : Prop, p → q → p ∧ False",
      "version": "4.29.1",
      "proofIdentifiers": ["And.intro"],
      "allowedAxioms": [],
      "timeoutSeconds": 20
    }

Lean elaborates the sealed theorem, rejects forbidden syntax and axioms, and independently
checks that the term does not prove the well-formed negative target. The coordinator reviews
whether the theorem models the requirement. The local developer is gated on the successful Lean
receipt and the proposal's graph scope. The local critic has no product test tool. Each attempt
leaves a receipt, intermediate artifacts and a terminal status under the run directory. A blocked
or revision-requested attempt can be retried with a new run linked through parentRun.

Read receipt.json when monitoring. It records stage status, input hashes, actual model and runtime
identity and native controls observed from each call. Review pending-review separately from
product acceptance. The coordinator rechecks the Git and graph baseline, validates the actual
changes, and uses [product controls](product-controls.md) for the source graph, exact implementation
tests and applicable authorized product checks. Use the approved save procedure for journal
Git/Dolt data and use the product repository for its development graph.

For a real project, include journal with gitCommit and doltRevision in the task. After reviewing
the run, verify its live Dolt working state with the project tools. Capture then checks the
journal branch, its current Git commit and its committed Dolt pin:

    python infrastructure/deploy/tools/local-agents.py capture --receipt <attempt>/receipt.json --journal-checkout <journal> --project <id>

Review the new JSON under projects/<id>/knowledge/local-agent-runs/ and include it in the
standard scoped journal save. The captured record has the recipe, tool hashes, stage states
and artifact hashes. It checks artifact integrity and model identity fields for a locally trusted
run. Only the coordinator records the review decision. Keep raw prompts, Lean files, text
replacements, machine paths, model files and native logs in the local run directory. Apply
approved typed graph changes through the normal product and journal tools under one writer.


## Retry a failed critique

For an active workspace use the [review command](workspace.md). For a
standalone run, pass the original task bytes and retain the SHA-256 from the
failed run's recorded evidence. The following command uses a new run ID.

    python infrastructure/deploy/tools/local-agents.py run --host <machine-binding> --recipe <recipe> --checkout <source> --runs <runs> --task <task.json> --retry-critic <failed-run>/receipt.json --receipt-sha256 <saved-sha256>

The local runner checks the source revision and blob identities, task, roles,
Lean receipt and negative control, prompt hashes, proposal bytes and the
applicable plan. The original agent directory must contain its execution.json
and recorded artifacts. A compatible recipe may adjust the critic's output
and execution limits. It must keep the same models and other role settings.
A new attempt references the earlier receipt via criticRetry. Its first three
stage timestamps and outputs are retained, with reused events in the monitor.
The new critic can still request changes. A successful proposal stays pending
primary review. Journal capture requires the original declared Git/Dolt pair.

If the process died before recording a terminal receipt, preserve its directory
and use a new full attempt. Changes to source, task or role contract also need
a fresh run. A receipt hash binds bytes within the trusted local workspace.
It cannot authenticate an attacker-controlled store.

## Workflow 4 review

Use the default workstation recipe to run Goedel-Prover for research, Qwen for development,
and Muse Glimmer for the first critique. Projects can bind another qualified model to each role.
The task ID matches the proved product plan ID. Set task.plan to the exact reference returned by
product-development.py plan, including its path, sha256, receipt and receiptSha256. Set
task.journal to the Git/Dolt pair from that plan receipt. The runner checks the selected plan
before model execution. It keeps the original source unchanged and writes proposed text as an artifact.

Apply the ready proposal byte for byte after reading the local critic's findings. Generate and
commit the product graph, run each graph-declared test with its failing control, and perform
the planned product acceptance when applicable. Prepare the Workflow 4 change record under
knowledge/product-changes/ with the exact test and acceptance evidence.

Run these commands from the installed journal or architecture checkout:

    python infrastructure/deploy/tools/local-agents.py request-review --record <draft-change> --checkout <product> --receipt <local-attempt-receipt> --journal-checkout <journal> --project <project-id> --reviewer <separate-agent-id> --model <primary-model-id> --output <local-request>

Give the request file and the returned requestSha256 to an independent agent of the primary model.
It reads the exact code diff, plan, Lean evidence, tested controls, first critique, and product
acceptance. Ask it to return version 1, requestSha256, reviewer, verdict, findings and summary.
Use ready for an accepted candidate or revise for one with a blocking finding. Each finding has
severity (note or blocking), path (a proposed source path or the empty string), and detail.
Keep the identity of the actual reviewer and its model in the request. The coordination bridge
relies on the coordinator to supply the independent agent's genuine response. Its receipt checks
the ordering and input identities in a trusted local workspace.

    python infrastructure/deploy/tools/local-agents.py complete-review --record <draft-change> --checkout <product> --receipt <local-attempt-receipt> --journal-checkout <journal> --project <project-id> --request <local-request> --response <local-response> --evidence knowledge/product-evidence/<review>.json

Add the returned agentReview reference to the draft, then run product-development.py finish and
the journal save. An accepted review binds the two role identities, source bytes, Git tree, plan
and tested evidence. A changed proposal or test receipt requires a new request. A blocking critique
is retained locally for the next iteration. Keep source-bearing review requests and raw model
responses in the local workspace.

## Compose large changes

When the intended response or the critic's input exceeds the selected model's token budget,
divide the change into independently understandable tasks. Each worker task has its own draft
filename and scoped objective. Keep the same task ID, product, original Git baseline, approved
plan reference and journal pair in all tasks. Use `sourceSlices` to assign disjoint original
line ranges when several workers change one file. Additional read-only context can overlap.
Run research, Lean, development and critique for each task. Reuse an existing complete run
when all its bound identities still match. Retry a failed or incomplete part on its own.

In the project's local request directory, write a composition manifest with `version: 1`,
`task` (the plan ID), `product`, `baseline`, `plan` and `journal` copied from the worker
task, and `runs` containing 2–48 approved worker run IDs. Declare every intended change in
`coverage`, for example `{"src/a.py":[[5,8],[30,31]],"tests/test_a.py":"whole"}`.
List ranges as used by the developer's responses, in ascending order. Use `"whole"` for
unsliced replacements and new files. Extra, missing, duplicate and overlapping changes
require a corrected run selection or scope.

Run `agent-compose` with the manifest's filename stem, or invoke
`local-agents.py compose --manifest <file> --runs <run-root>`. The command reconstructs the
complete files and compiles the final bytes of each changed `.py` and `.pyw` file in memory
with the AGPK Python interpreter. Individual source ranges may span an incomplete statement.
A syntax error identifies the file and line so the coordinator can replace the contributing
worker run and compose again. Successful composition records the full before/after hashes
and returns the composition ID and proposal path. The same inputs reproduce the same ID.
Select the composition ID in the
usual managed review request after applying the exact proposal and passing the product's
tests. Its independent primary critic gets the full Git diff and all component critiques.
A successor plan requires worker evidence bound to that successor.
