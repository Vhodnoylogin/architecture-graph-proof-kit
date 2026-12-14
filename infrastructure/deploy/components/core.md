# AGPK core

The core defines shared graph and verification rules. The installable project module
(`project_module.py`, applied by `init-project.py`) creates the project's own journal,
initial graph roster and configuration templates. Project-specific commands and test
procedures are supplied by the optional extension through `project_adapter.py`.

The installer supplies the local project lifecycle. It selects and verifies one pinned release,
resolves scope, installs the client adapter, loads requirements and project context, and
coordinates the checks and save for the current task. Use it with the
[required storage and graph components](required.md).

| Responsibility | Entry point |
| --- | --- |
| Verify and install a release, create or recover a journal, replace a pin on a rehearsal copy | `package_runtime.py`, `init-project.py` |
| Resolve the active project and client adapter, retrieve approved knowledge and obligations | `AI.md`, project map, `paths.py`, `context.py`, `ledger.py` |
| Apply the enrolled product workflow and associate evidence with the exact source revision | `product-development.py`, `product-gate.py` |
| Save the active journal and database checkpoint locally | `save.py --local-only` |

Install Python 3.12 and Git on the workstation, then use the pinned ZIP and
[start guide](start.md). Keep three roles distinct.

- The AGPK source repository builds common releases. The selected archive supplies the
  tools, rules and adapter files.
- The journal stores approved requirements, decisions, evidence and its exact Git/Dolt pair.
  Git tracks the archive pin. Installed tools in a package-backed checkout are a local projection.
- Each product keeps its source, versioned tests and development graph together. The journal
  ties verified product changes to their provider capabilities and consumer requirements.

Managed verification and agent commands use the bundled local resource queue. For
continuous supervision of registered product checkouts and trusted client events, follow
the [recommended components guide](recommended.md).

Run builds, proofs, tests, reviews and product checks locally. Git is for versioned data and
approved findings. Keep raw prompts, heavy logs, hardware bindings and secrets outside Git.
Follow the journal's scope and the applicable product gate before treating a result as verified.

[Journal package and rollback](../knowledge/local-package.md) ·
[Product controls](../knowledge/product-controls.md) ·
[Host queue](../knowledge/resource-manager.md) ·
[Supervisor](../knowledge/cycle-supervisor.md)
