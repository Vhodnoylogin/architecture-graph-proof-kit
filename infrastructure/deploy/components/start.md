# Start with AGPK

Use this entrypoint when the owner asks to deploy, restore or apply Architecture Graph & Proof Kit.
Read the [component catalog](components.json) and the guides for
[core](core.md), [required graph and database](required.md), and
[recommended runtimes and profiles](recommended.md).

For setup or an explicit architecture update, review optional [domain profiles](../knowledge/project-architecture.md#domain-profiles) with the lead before selecting tools. Keep existing project decisions.

## Guided setup and later changes

For a URL read AGENTS.md at the selected revision first. Obtain the published release
and verify its archive and source identity. Accept an existing clone or extracted
package after checking its origin. Ask for the destination only if unknown.

1. Determine whether this is a new project, restore, or configuration change. For a
   journal read AI.md, its lock, goals, adopted role plan and tool requirements first.
   Reuse those decisions. Ask only about missing data, drift or new machine choices.
2. For a new project ask what outcome matters, who collaborates and which constraints
   are critical. Recommend a profile or combination and explain tradeoffs. Confirm
   the choice and lead model before detailed questions. Stage a proposal using
   [profile classes and execution](../knowledge/role-runtime.md). Keep additions
   minimal and justified before verification. Never weaken workflow requirements.
3. Agree on the tool directory. Ask separately whether to persist AGPK_HOST_STATE
   for discovery by other instances. Check existing queues first. Use the agreed
   root for the process if persistence is declined. Install and qualify tools with
   tool-roles and its checked inputs. Report unresolved roles. Generate client files
   only for the chosen adapter. Preserve existing user settings and trust choices.
4. After deployment answer configuration questions with workspace.py description,
   project-architecture and tool-roles. Preview changes before adoption. For moves
   use stage-relocation, verify the staged graph and use switch with rollback.

## Select tools by capability

The main model owns [tool selection](../knowledge/tool-roles.md). Before
installation or upgrade, identify roles and required formats, survey the
host, research current compatible upstream releases and review the choices
with the owner where a preference or installation decision is needed.
Qualify the selected profiles and reread toolRoles after deployment.

## Identify the project and the operation

1. Resolve the project ID, local session root, primary journal Git checkout and
   product checkout or checkouts. A release of the AGPK source repository supplies the
   toolkit. The journal repository supplies journal data, coordinating graph and its
   exact Git/Dolt history. Each product repository supplies its code and development graph.
2. Select the mode from the owner's task. A new journal needs a qualified release and an
   empty session root. To restore an existing journal, use the release pinned in the
   selected journal snapshot and its matching Dolt transport ref. To upgrade, preserve
   that exact pair, pending files and local settings, then rehearse the requested
   candidate in a separate checkout and session.
3. Obtain the trusted architecture pin and matching local ZIP. Stage the pinned Dolt
   runtime and the dependencies required by the chosen workflow. Keep the existing ZIPs
   needed for rollback and historical recovery. Choose Codex or Claude for the client.

## Deploy and verify locally

- For a **new journal**, follow the [new-store procedure](../knowledge/project-adoption.md#start-a-new-journal)
  and use the [required component checklist](required.md). On a local-only installation,
  supply both `--journal-store` and `--release-dir`; use an absolute path for each.
- For a **restore**, follow the [exact-snapshot procedure](../knowledge/local-package.md#restore-and-use-the-exact-snapshot).
  Confirm the active project branch, `architecture-lock.json`, Git-pinned Dolt revision
  and graph readback. For an **upgrade**, follow the
  [rehearsal and acceptance procedure](../knowledge/project-adoption.md#update-or-migrate-a-journal).
  Require project-specific data and tool checks before changing the working session.
- Select `--formal-tools off` to start with the mandatory components and inspect stored
  evidence. Use a provisioned solver and `--formal-tools install` when the task needs
  local replay. Select Lean and agent bindings according to the enrolled product workflow;
  a missing required runtime blocks that workflow until it is available.
- Start a client session from the session root and read its generated
  `AGENTS.md` or `CLAUDE.md`, the shared [AI map](../../../AI.md) and the active project map.
  Check the output of `context.py pack` for the task. Verify any hooks the workflow relies on
  in an actual isolated client session.

## Begin work in the installed project

Read the requirements and run `product-development.py start` for the resolved product
and checkout. Inspect graph impact before changing a provider. Follow the
[product controls](../knowledge/product-controls.md) for design proof, graph updates, tests
and applicable authorized product acceptance, then register and save the result locally.
Use the [AGPK preparation requests](../knowledge/cycle-supervisor.md#before-the-first-source-edit)
for explicit workflow operations. Codex uses its normal permissions for shell and source editing.
For Codex development, follow the [graph activity workflow](../knowledge/cycle-supervisor.md#graph-activity-in-codex)
to read product context before work and record its outcome for the local journal graph.
Keep proof, source revision, test and observation evidence attributable to their exact inputs.
Use Git and Dolt for versioned persistence. All computation runs locally. Publish completed
facts only with the owner's authorization.

For a configured project follow the [workspace deployment and lifecycle guide](../knowledge/workspace.md).

## Product readiness

Follow [product intake and owner review](../knowledge/product-intake.md). Check workflowReadiness
for every product after installation, recovery, activation and switching. Present the selected
guarantees to the owner. Preserve missing baselines as pending and run preflight per change.

## Test design in the main workflow

During requirement analysis, derive typical inputs and boundaries. Include tests
in the main assignment. Each test must be atomic and cover one observable property.
Define its expected result and counterexample before code. Delegate to a fresh
writer and have the critic check independence and diagnostic precision.
Return evidence to the same assignment. See the workspace guide in
infrastructure/deploy/knowledge/workspace.md for the tests field.

For enrolled products, follow the [description and specification protocol](../knowledge/product-description.md) before implementation.

### Optional questionnaire
For several related choices offer the local [questionnaire](../knowledge/questionnaire.md)
after project activation. Keep a single question in chat. Ask about scope before details.
