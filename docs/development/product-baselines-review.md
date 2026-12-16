# Product baseline review

The 6434884 bootstrap (init-project.py 1037) ends after setup. workspace.py
deployment and migration commands assess layout and client state. The old
upgrade_rehearsal._inputs and workspace_upgrade.stage copy graph bindings and
identities without owner pins. product_authority.configured accepts one local
commit or one signed file set. product_plan._fingerprint uses that same pin for
new plans and previously compared the complete requirements file by default.
Historical replay already supported comparing selected closures.

ProductBaselines.lean checks selection, separation, stale signatures and shared
premises under the assumption of trustworthy signature verification and accurate
dependency sets. Removing selection from the transition failed the isolation theorem.
HubClaims.lean checks the admission predicate and first-holder rule. Neither
model proves Python, operator intent, client trust, Git or OS behavior.

## Local reproduction

Use Python 3.12, OpenSSH, the pinned Dolt binary, Lean binding JSON and Z3 Python.
Run both Lean files with the bound Lean. From docs/development run each Python
exercise with --dolt PATH --lean PATH --z3 PATH. Use fresh temporary directories.
Run workflow_entry_check.py twice, with only AGPK_TEST_SIGNED_COUNTER=1 or
only AGPK_INTAKE_TEST=1. Run product_baselines_check.py and baseline_restore_check.py
without either variable. Run hub_claims_check.py and workflow_entry_controls.py
without arguments. All fixture keys are disposable. No live products are needed.

The 7e832f7 infrastructure tree passed 34 installed signed-path checks, 4 intake
checks, 27 multi-product controls and 6 recovery controls. The concurrent run uses
four independent plan fingerprints, actual Lean and Z3 workers and four Git bases,
with seven additional W2 policy entries. It checks exchanged receipts, surviving
neighbour plans, changed contracts, legacy scope, retained drafts, missing trust
and simulated tool absence. One product additionally exercised staged implementation
and test efficacy. Cold restore switched roots and host state on the same machine
from a 1ddb462 package. Separate controls passed 8 hub/claim and 14 workflow checks.
A targeted 204-test regression run passed during development. This is not a full
release qualification or a live Desktop test.

## Remaining boundaries

Deployment relies on committed graph declarations and model files. Group unrelated
knowledge into different documents. Missing inputs require lead-model research.
Review signatures require externally protected trust roots. A legacy project-wide
signature remains subject to its old manifest rule until the owner retires it.
Readiness is a prerequisite for change-specific proof. New-product enrollment
requires a prepared checkout, a recorded default and a lead-model classification
of the current prompt. No arbitrary shell interception or semantic intent inference
is claimed. Local task histories link plan attempts within a task. New assignments
must reference earlier work explicitly. Follow infrastructure/deploy/knowledge/product-intake.md.
