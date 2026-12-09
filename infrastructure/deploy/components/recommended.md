# Recommended components

Provision these local runtimes for the checks and worker roles that a project actually uses.
Policies can require a recommended component for a selected workflow. A missing required
runtime blocks that verification or workflow stage. Base Git/Dolt recovery, graph reads and
access to retained evidence can work without these runtimes.

| Component | Role |
| --- | --- |
| Z3 | Check observable design contracts, reachability of an accepted domain and counterexamples to weakened candidates. Required by managed formal design checks. |
| Native Lean | Check compositional architecture obligations in Workflow 3 and 4, plus modeled test efficacy in Workflow 4. |
| Local inference runtime and models | Propose proofs and graph updates, develop against a verified plan and critique the exact proposal. Workflow 4 requires recorded local roles and a separate primary-model review of the tested candidate. |
| Product build, test and acceptance tools | Run the product's actual test commands and authorized product scenarios, as required by the approved plan. |
| Hyperon / MeTTa | Optional comparison backend for evidence applicability in the dependency graph. |
| TLC and Java | Replay the kit's architecture models during local release qualification. |

## Z3

Run deployment with `--formal-tools install` or from the kit run the pinned installer below.
Set `$wheelhouse` to a directory with the pinned wheel for the execution environment.
Omit that argument only when obtaining the pinned dependency is permitted.

```powershell
python infrastructure/deploy/tools/formal-install.py --wheelhouse $wheelhouse
```

From the installed journal, verify solver health against the shared claim before replaying a
project's authored claims. Pass `--strict` for an actual proof requirement.

```powershell
python infrastructure/deploy/tools/formal-verify.py --commit HEAD --shared --strict --mode auto
```

Selecting `off` keeps the saved data and evidence available and reports `disabled` for a new
verification. Ordinary graph queries need no solver. An enrolled design gate still needs the
proof dictated by its policy.

## Lean

Install the official native Lean release for the version declared in the approved model. Keep
its standard library in the same distribution. Use the [pinned pilot recipe](../profiles/local-agents-pilot.json)
for its example version and Windows release asset. Verify the trusted archive and record the
installed executable's SHA-256. Save a local JSON binding with its absolute `path` and lowercase
`sha256` under the account's shared host state at `toolchains/lean/<version>.json`, or use the
project-local override `local/architecture-lean.json`. AGPK checks the executable identity and
Lean version. Do not commit the binding. With the trusted executable and binding destination
set to absolute local paths, create the binding in PowerShell as follows.

```powershell
$boundLean = @{
    path = (Resolve-Path -LiteralPath $leanExecutable).Path
    sha256 = (Get-FileHash -LiteralPath $leanExecutable -Algorithm SHA256).Hash.ToLowerInvariant()
} | ConvertTo-Json
[System.IO.File]::WriteAllText($leanBinding, $boundLean)
```

Run the bundled gateway model against the binding from the kit or extracted package. Set
`$leanBinding` to the absolute binding path.

```powershell
$model = 'infrastructure/deploy/examples/product-architecture/gateway-model.json'
$proofs = 'infrastructure/deploy/examples/product-architecture/gateway-proofs.json'
python infrastructure/deploy/tools/architecture-model.py check $model
python infrastructure/deploy/tools/architecture-model.py verify $model $proofs --lean-binding $leanBinding
```

Expect `structure-valid` and `proved-model` respectively. A draft produced by a prover model
becomes a proof only after native Lean accepts the declared theorem and the project's evidence
checks bind it to the approved model. In Workflow 4, also execute the exact test and its failing
control against the pinned code. Record the scope of the modeled inputs, runtime checks and
product observations separately.

## Local agents and model bindings

The [pilot recipe](../profiles/local-agents-pilot.json) uses Goedel-Prover-V2-8B for Lean research
and graph proposals, Qwen4-35B-A3B for development, and Muse Glimmer 30B for local critique.
These are recipe choices. The project records the actual recipe, model and runtime provenance
used in each run. A replacement on another workstation requires a compatible recipe and a new
qualification of that host.

1. Plan using `local-agents.py plan-install --directory <models-directory>`. Check available
   disk, RAM, supported VRAM telemetry and the model and runtime asset hashes. The full pilot
   needs about 50.2 GiB for weights plus runtime and temporary files.
2. Prepare the local binding files and repeat the plan with `--host <host.json>` to validate
   placement before downloading. Obtain the exact listed assets in local directories outside
   Git. Keep the Qwen shards together. Verify all downloaded hashes, bind the trusted native
   llama.cpp executable and adjacent libraries, and add the Lean binding.
3. Run `local-agents.py doctor --host <host.json>` with the selected recipe. Follow the
   [host binding and role qualification guide](../knowledge/local-agents.md) and run one
   bounded pilot on a disposable fixture. Keep inference on the local host, using the shared
   resource queue. An installation or a successful doctor check alone is not an executed role.
4. For an enrolled Workflow 4 change, use the pinned formal plan and the real run receipt.
   Apply the reviewed proposal, run graph-bound tests and the applicable product acceptance,
   then request independent primary-model review for that exact candidate before journal save.

## Queue and continuous supervision

Managed launches share the host queue. Follow the [resource manager guide](../knowledge/resource-manager.md)
to inspect queued and running jobs. Use the [supervision guide](../knowledge/cycle-supervisor.md)
to enable and check the observer for an enrolled journal. Verify trusted client events in a
new isolated session. A quiet report alone gives no coverage evidence for an unregistered chat.

[Optional runtime installation and placement](../knowledge/tool-runtime-placement.md) ·
[Local role deployment and receipt capture](../knowledge/local-agents.md) ·
[Formal verification](../knowledge/formal-verification.md) ·
[Local release qualification](../knowledge/architecture-development.md)
