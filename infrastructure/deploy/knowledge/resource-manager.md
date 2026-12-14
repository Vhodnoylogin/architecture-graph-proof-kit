# Shared local resource queue

One AGPK queue serves all package copies, projects and clients on the host under the same OS
account. The manager uses a versioned SQLite database and serialized admission transactions. No
project creates its own manager process. The default host state is `%LOCALAPPDATA%\AGPK\host` on
Windows, `~/Library/Application Support/AGPK/host` on macOS and `$XDG_STATE_HOME/agpk/host` on
Linux, with `~/.local/state` as the Linux fallback. All clients must use the same local filesystem
directory. `AGPK_HOST_STATE` lets a workstation pin this directory or a test isolate it. Use one
setting for every active client. Never put this database in a Git checkout or on a network share.

The host state also provides a common `toolchains/` cache for new pinned Z3 and Dolt
installations and for version-specific Lean bindings. Compatible projects reuse the installed
programs. Existing Dolt executables and journal data stay in their original locations, and
different artifact pins may coexist. Pass a common workstation binding to the local-agent
runner to reuse the same model weights and native inference runtime across projects.
The inference adapter serializes requests sharing the exact ordered model weight fingerprints
across participating projects. Distinct weight sets can run concurrently within available
resources. Each finite request starts its server when admitted and shuts it down afterward.

## Admission and execution

1. A client declares an independent launch with its tool ID, optional project ID and an estimate of
   physical RAM, CPU slots and VRAM. AGPK's native adapters derive this estimate from their workload
   or installed runtime binding. Use an NVIDIA GPU UUID, or its `nvidia-smi` index on that host.
2. The request receives a durable ticket. Before admission the queue compares its estimate with
   measured host capacity and every admitted reservation. It admits each feasible request in a
   single transaction. An older feasible request takes precedence over a later competing request.
   For the first ten seconds, smaller requests may proceed when an older request cannot currently
   fit. After that the queue holds available portions of the older request's capacity for it.
   Requests that fit within spare resources still proceed. Eventual admission requires earlier
   reservations to finish and sufficient host capacity and telemetry to become available.
3. A queued client waits without using its tool execution timeout. Once admitted, it revalidates
   mutable execution assumptions where relevant, such as the chosen product revision, and starts
   the tool. Completion, failure, cancellation and interruption end its reservation. Requesting more
   than known physical capacity fails explicitly. If telemetry temporarily disappears after a GPU
   was identified, the request waits for a new measurement.

The queue samples physical memory and CPU utilization and reads NVIDIA VRAM through `nvidia-smi`.
On Windows, background verifier interpreters start with a hidden console that their ordinary
children inherit. This also keeps console output hidden for a pinned verifier with older
subprocess calls. Direct native probes owned by the current package use a windowless launch.
Other VRAM telemetry providers require a host adapter before GPU requests can be admitted. Estimates
are reservations, not OS quotas. The calculation conservatively subtracts existing reservations
from observed free capacity, which can partially count an active tool's footprint twice. External
programs can still change the reported availability after a grant. CPU slots are admission units.
Set the tool's own thread limit when one is available. Plan machine-specific headroom accordingly.

The manager runs native commands with their argv and closes standard input by default. AGPK checks
local execution before allocating resources. The calling workflow remains responsible for project
authorization, product-test permission, artifact pinning and task scope.
On Windows, the managed runner defaults to a console-free launch. Noninteractive Git and Dolt
checks also request this at their own launch sites because process creation flags are not inherited.
The manager stores tool/project IDs, resource estimates, states, times and exit codes. It does not
store command arguments, prompts, environment contents, model responses or Git credentials.
Liveness uses process identity. If a requester disappears, the manager reconciles its rows at the
next admission or status check. A known live native child retains its reservation in `draining`
state until the child exits. If a client is
closed while it is still queued, the request becomes interrupted. It is not replayed silently.

## Operator commands

```powershell
python infrastructure/deploy/tools/resource-manager.py status
python infrastructure/deploy/tools/resource-manager.py run --tool lean --project-id example --ram-mib 512 --cpu-slots 1 -- lean proof.lean
```

Run separate invocations for independent launches. `status` shows available CPU/RAM/VRAM and recent
tickets, including the reason an item is waiting. A Python adapter uses `resource_manager.run` for a
finite command, or acquires one lease for a supervised native server and records its process ID.
Keep the server lease until shutdown. Retain its ticket ID in tool evidence when available. Do not
hold a journal write lock while waiting for host resources. Use only pinned, already-authorized
commands. The queue is a cooperative local admission layer. It cannot enforce use by software
started outside AGPK or by independent OS accounts that do not share the same state directory.
Routine Git and Dolt transport/storage commands keep their existing storage transaction handling.

The resource-admission SMT checks cover the fit rule, backfill hold and exclusive model admission,
and show counterexamples when VRAM or the age limit is omitted. The runtime tests separately race
independent project clients, check queue progress, exercise native process timeouts and verify that
the host lock can be reused after exit.
