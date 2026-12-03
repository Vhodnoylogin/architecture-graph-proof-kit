# Optional tool runtimes

Tags: architecture, deployment, verification

The host runs Python 3.12 or newer for deployment, journal tools and the Git/Dolt interface. Project branches, the current Dolt store, contracts and retained evidence stay on the host. Windows runs Windows product tools such as MSVC, Skyrim, SKSE and MO2. A native Linux project uses its native Python, Git and Dolt.

| Tool | Placement and role |
| --- | --- |
| Z3 4.16.0.0 | Optional pinned runtime on the host or in Ubuntu under WSL. Checks declared SMT models and the relation to the approved goal. |
| MeTTa / Hyperon 0.2.10 | Optional pinned runtime. Compares the Python evidence applicability calculation with symbolic rules on a read-only projection of a Git/Dolt snapshot. |
| GCC, CMake, Ninja | Ubuntu or native Linux for ELF build and portability checks. Use the Windows toolchain for Windows product binaries. |
| TLA+ TLC | Architecture model checking on native Ubuntu in CI. A local Java installation can replay the same pinned JAR. |

OpenCog Classic AtomSpace and its Atomese language are separate from the Hyperon runtime. The architecture uses neither Classic AtomSpace storage nor its rewrite engine. [OpenCog AtomSpace](https://github.com/opencog/atomspace) · [Hyperon](https://github.com/trueagi-io/hyperon-experimental)

## Install and select on a machine

Use CPython 3.12 with working `venv` and `ensurepip` for both tools. The bundled Hyperon lock covers Linux and Windows x86-64 CPython 3.12. Run the following in the environment that will execute the workers. For WSL, open Ubuntu and run the script using the Windows checkout path mounted under `/mnt`. Keep the runtime root on that environment's writable local filesystem. The installer supports `--wheelhouse <path>` for offline installation and repeated `--tool z3` or `--tool hyperon` to select tools.

```sh
python3.12 /path/to/checkout/infrastructure/deploy/tools/install-optional-runtimes.py
```

On Windows with WSL the mounted checkout supplies the installer and lock files. The guest installs only generic runtimes under `~/.local/share/ai-project-meta/runtime`. The installer prints the interpreter paths. On Ubuntu installations without a working venv interpreter, provision one using the distro packages or a separately verified CPython distribution.

Configure the **host** file `~/.ai-project-meta/tool-runtimes.json` with the installed interpreter paths. Include only the tools you want to route explicitly. Per-invocation `AI_TOOL_RUNTIME_CONFIG` can point to a different local file or be set to `off` to ignore the machine file.

```json
{
  "version": 1,
  "z3": {"distribution": "Ubuntu", "python": "/home/alex/.local/share/ai-project-meta/runtime/venv-z3/bin/python"},
  "hyperon": {"distribution": "Ubuntu", "python": "/home/alex/.local/share/ai-project-meta/runtime/venv-hyperon/bin/python"}
}
```

Omit `distribution` for an absolute native interpreter path. With no Z3 entry, the verifier looks for its regular project-local pinned environment. `init-project.py --formal-tools install` checks a configured runtime or installs that regular environment. The project setting `formalVerification=off` disables Z3 runs and keeps previous evidence accessible. Runtime bindings are machine settings and stay outside Git and Dolt.

The host sends the pinned worker and bounded inputs over stdin. WSL opens a private directory on verified `tmpfs` and returns results over stdout. Each request has a deadline. The guest workspace is removed when the worker returns, including its own timeout path. A forcibly interrupted guest may hold temporary files until WSL stops. The worker boundary keeps project paths out of the request protocol. Execute trusted workers and configure trusted local interpreters.

## Windows without WSL

Install the host Git, Dolt and Python and use the normal installer and journal commands. Fresh deployment and restoring an existing project use the same Git/Dolt protocol. The standard graph queries and Python evidence review run on the host. If configured WSL becomes unavailable, normal evidence review reports the missing comparison and still returns the Python analysis. Requiring MeTTa explicitly makes that comparison fail visibly. Formal checks report `unavailable`, or `disabled` after opting out. Strict formal verification requires a completed proof. Previously verified knowledge retains its provenance and can be read.

For host-side proof checks, omit the WSL Z3 binding and run `formal-install.py` with compatible native Python. A missing Hyperon binding has no effect on deployment, Dolt or the ordinary graph workflow.
