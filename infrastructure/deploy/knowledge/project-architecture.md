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
