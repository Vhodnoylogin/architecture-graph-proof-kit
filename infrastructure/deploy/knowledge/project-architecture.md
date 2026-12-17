# Project architecture API 1

Keep one portable procedure graph at projects/<id>/architecture/profile.json in the journal.
The project owns its procedures, evidence and rationale. Version the package separately.
Existing lifecycle rules, extension locks, product controls and authorizations retain their own validators.

```json
{"api":1,"project":"demo","procedures":{
 "review":{"state":"adopted","after":[],"action":"Compare public contracts","check":"Record affected consumers"},
 "trial":{"state":"proposed","after":["review"],"action":"Replay client input","check":"Record exact snapshot"}
}}
```

A chat may propose and implement a project change through a journal assignment. Link the
objective, affected procedures, evidence and rollback in the journal graph. Commit proposed
steps first, inspect on a disposable project, record review and change state to adopted.
Retire dependents first or in the same commit. Revert the project change to roll back.
Use unique portable IDs and a DAG of up to 64 nodes. Scope every save to the project.
Use workspace.py --project ID project-architecture to inspect the committed graph.
Refresh the federated graph after saving. Codex reads adopted steps at the exact context
revision in prerequisite order. Inspect the full profile if the prompt contains a pointer.
Old journals without a profile keep their existing behavior. Invalid profiles yield a
diagnostic without removing graph access. Profiles are declarative guidance for the lead,
never executable hooks, proof, authority or permission to change shared infrastructure.
Use the existing extension installation procedure for executable additions.

## Domain profiles

During setup or an explicit project architecture upgrade, list the domains and select
zero or more by the actual task. No selection keeps existing behavior. Run from the
kit root. Replace REV with the full journal SHA and use a fresh external staging path.

    python infrastructure/deploy/tools/profile_bundle.py --project demo
    python infrastructure/deploy/tools/profile_bundle.py --project demo --domain writing --domain mathematics --journal JOURNAL --commit REV --out STAGE

For a new project with no journal omit both journal arguments. For an existing journal repeat the command with --verify before scoped save. Keep receipt.json outside Git. This is a point-in-time check, so use the same expected SHA at save. Inspect both staged
files and their diff against the same revision. On concurrent change regenerate.
Commit profile.json and domains.lock.json together under projects/demo/architecture
through the scoped project save. Never overwrite work in progress. The lock stores
selected versions, digest and original procedures for three-way comparison.
New procedures remain proposed until normal project review. Active procedures,
local edits and removals require explicit reconciliation on upstream change.
To detach, remove the lock in a separate reviewed journal revision and retain
the procedures as local. Reconcile names before importing again. Roll back both
files together. Runtime reads only the committed API 1 profile.

### Maintaining the catalog in AGPK

Use only authorized local clones and explicit observations from reviewed journals.
Run python infrastructure/admin/tools/domain_profiles.py observations.json.
Each array item identifies repo (local path), commit (full SHA), project, step,
lineage (independent origin), domain and problem (canonical IDs). Verify lineage,
scope, evidence of success and rights separately. Treat forks and shared imports
as one origin. Compare reports locally before publishing any source metadata.

The analyzer hashes exact action, check and prerequisite structure. It ignores
step IDs and dependency order. Different wording needs human semantic review.
Two independent matching projects justify domain review. Cross-domain matches
justify a core review with counterexamples from unrelated tasks. Neither route
authorizes a change. Reject accidental similarity, failed trials and local secrets.
Write a generalized procedure in infrastructure/deploy/tools/domains.json,
increment its domain version and test composition, collisions and existing journals.
Keep executable mechanisms in separately reviewed kit or extension changes.
The initial templates are design examples, not findings about external projects.

## Project role contracts

At setup select profiles for substantive work with the lead. Use the task's workflow for
actual gates. Everyday covers separate tasks, indie favors a small host, enterprise
adds documentation, provenance and license review, shrapnel covers separate products
on a shared platform, creative keeps variants, writer inherits creative and stages
the writing domain, management preserves a baseline and checks drift and rollback.

    python infrastructure/deploy/tools/profile_bundle.py --project demo --role-profile indie --role-profile shrapnel --journal JOURNAL --commit REV --out STAGE

Repeat with --verify. Inspect receipt.json and save only the named outputs under
projects/demo/architecture using the same expected SHA. For a new journal omit both
source arguments. Treat role-plan.json as a proposal. Review locally and set its state
to adopted in a separate project decision before using it in context. To replace a plan
provide --replace-role-digest with its existing digest. A replacement of an adopted plan goes to role-plan.next.json. Keep the active plan until review. On acceptance replace role-plan.json with the adopted replacement and remove the pending file together in one scoped save. Revert the journal change to recover. Procedure adoption is
separate. Existing journals with no role plan have no new obligations.

The policy is a portable target for work requiring those roles. Merge minima by maximum,
capabilities by union and prefer the smaller resource envelope. A small host means
prefer existing lightweight bindings and queue costly work. Real limits come from the
host manager. Never weaken a workflow to fit a device. Each role has adapter positions.
Brain selects and decides. Respect the user's choice of lead. Critics review independently.
Routine work favors local workers after deterministic utilities. Free delegation is
explicit only. Verifiers check a specified model. Graph and history are infrastructure
interfaces. Multiple positions can share a backend. Keep distinct identities for agents.

    python infrastructure/deploy/tools/workspace.py --project demo --input LOCAL.json project-architecture

Example local input

    {"candidates":[{"id":"lead","position":"lead-model","capabilities":["decide"]}]}

Use one identity per executor. Inspect missing seats. Optional roles have zero minimum.
For a specific task supply required roles in the local input, e.g. "required":["routine","verifier"].
A proposed match does not attest identity, independence, legal compliance or proof.
Exclude authors from review, check provenance, and qualify actual programs through
tool-roles and the hub. Existing researcher/developer/critic jobs and approval checks
still govern execution. No provider calls, installations or grants occur here.
