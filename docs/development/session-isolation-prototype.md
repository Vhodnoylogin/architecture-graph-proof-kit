# Session isolation: disconnected prototype

`experimental_session_isolation.py` is synthetic-only and has no product admission,
publication or live hook route. It records an exact Git commit and Dolt checkpoint,
reserves a durable machine-local ID range under a host lock, and restores a separate
journal and direct-Dolt working store without moving the shared Git or Dolt head.
An unfinished owned copy is quarantined, not deleted. Once the exact snapshot and
package projection are verified, its own host-staged backup is removed. A backup or
quarantine retained after failure needs manual review; no automatic age-based cleanup
or production retention service is implemented.

The host staging backup contains all source Dolt working sets. It is outside the session
area, must be excluded from ordinary AGPK reads and requires host-managed access and
retention controls. Those controls prevent accidental exposure through the supported
workflow; they are not a security boundary against an arbitrary process running as the
same OS account. A clean session clone includes only the selected committed `working`
branch and must match the exact Git-pinned Dolt checkpoint before it is exposed.

Each new session receives a stable non-overlapping host reservation in the signed BIGINT
range, checked against saved and currently working source values and the source range.
The reservation survives a crash before the session intent is written. Other fields in
`paths.json` are preserved. Other machines do not share this registry: publication must
still check all table keys and references for collisions and conflicting changes.
The allocator checks all BIGINT columns of each table in the Git-pinned native contract at the saved and working revisions. Native graph crash recovery requires separate qualification.

Git clones disable LFS smudging and network protocols other than local file access.
Pointers are not accepted as materialized files: the prototype attempts checkout only
from the source's default local LFS cache or verified working bytes. Fresh private checkout index entries are refreshed after materialization and the exact committed tree is checked. Partial mode records missing assets and gates operations that need them. Custom LFS storage requires separate qualification. The canonical product checkout and its pending work are never
cleaned or changed by this experiment.

`recover_graph_checkpoint` only accepts a single saved Dolt child with the exact
reviewed additive graph and no other table changes. It resumes the session's local Git
pointer commit and recognizes a completed retry. It does not combine session data with
the common journal. `experimental_row_merge_preview.py` is a pure conflict preview;
it does not write, merge or publish. A future publisher must freeze and compare complete
schema-aware snapshots, include every enabled extension and graph table, detect numeric
and composite key conflicts, preserve all neighboring working and staged changes, and
provide durable crash recovery. Until then publication is explicitly deferred.

The separate non-admitting W4 route has been exercised on package-projected synthetic
journals and with real Codex hooks. A default-off synthetic router now prototypes an
explicit isolate request and returns the separate journal and product checkout paths;
it is not qualified for live use. The original product's dirty work is not copied.
The bound source view provides paginated non-hidden status and explicit read-only file
access, and refuses unsafe Git filters or changed snapshots. Hook routing, delivery of
the actual user turn, simultaneous session copies and the full local recovery path need
independent end-to-end tests. Later user messages and prompt generation can be rechecked,
but no atomic synchronization with the Codex writer has been demonstrated.

### Experimental native-editor admission

A separate protected local `primary-edit.json` flag can enable a synthetic session-only native-editor trial. It is off by default and applies only to a product copy bound to the trusted hook session. It requires the exact prior start and experimental plan event, unchanged receipt and plan inputs, the original owner baseline, and the same observed user-history generation. The coordinator remains responsible for interpreting that history. A newly delivered user message requires reassessment before further edits; no atomic ordering with the external writer is claimed. The first proof requires a clean product baseline; later native edits may leave that session copy dirty while HEAD remains the same. Shell commands, product-gate admission, publication, and other sessions remain outside this trial. It does not make the experimental receipt a production approval.

The experiment also selects the split receipt for the session's ordinary typed stage and commit path, whose native pre-commit gate rechecks the session and seals the exact tree. The Workflow 4 test path replays the saved owner and technical provenance against that sealed commit. The session result is not published or accepted by the ordinary saved-product or pre-push gate. A subsequent user turn requires the coordinator's same-task reassessment, or a new plan when the task changed; it does not require an additional owner approval.

For a completed implementation, same-task reassessment is instead pinned to the exact sealed product commit and its baseline parent; it permits a previously declared test to proceed without repeating the formal solver. It does not permit further source edits on the new commit without an appropriate continuation plan.

### Reconciliation preview

The synthetic-only preview compares complete known Dolt tables, graph and unique keys across the pinned session base, saved session result, saved shared checkpoint, and shared working state. It refuses overlapping unsaved rows even when their bytes match, and leaves neighboring dirty rows in the working snapshot rather than attributing them to the session commit. Git comparison includes exact base/index/working bytes for incoming paths and refuses ignored files, aliases, staged overlap and indirect paths. Native extension tables, working conversions and ambiguous identities are refused. This read-only operation returns pending hashes, not a merged checkpoint, a queue, a durable recovery protocol, or publication. It does not block local session work. Snapshot rechecks detect ordinary concurrent changes, but cannot prove atomicity against an uncooperative writer or an ABA change.

### Ordinary primary-model W4 prototype

A separate host-controlled primary W4 flag qualifies a session-only trial of the ordinary plan command and `.receipt.json` schema. The receipt records `primaryModel` provenance with the original owner baseline and the coordinator's interpretation separately; the user's instruction is never presented as a signature over generated technical files. A confirmed paged start and confirmed paged proof remain required. The ordinary product gate and local test path recheck the session, full recorded user history, exact input snapshots and product baseline. The coordinator may reassess the same task after a new user turn without a new owner approval or a repeat of the formal solver; a materially changed task needs a new plan. This trial depends on retained local Codex session history and protected local task context. It is disabled by default and is not yet qualified for deployment or cross-host replay.

Historical replay can use a host-held HMAC observation of the exact receipt, source message identity, task binding, owner pin and prior user-history digest after the original session files or workspace are unavailable. This observation records what the trusted local host checked; it is neither a user signature nor permission to edit, and it does not establish the meaning of the instruction. Its key and witness stay in host-managed state under the same OS-account trust as Codex. If the key or witness is missing, that historical source is reported unverifiable. A new unrelated session gets its own anchor and can continue. Restoring a journal still requires its exact Git and Dolt objects and the same trusted host observation state.

## Isolated checkout and machine bindings

An ordinary primary request checks the enrolled product, exact observed session and user quotation before preparing a private copy. Its successful host snapshot stays in protected staging for recovery. A new project journal receives the selected branch history. A detached product receives the
history reachable from its selected commit on a session branch. The host copies the active
project’s verification settings and allowed-signers file. A new or resumed session can receive
missing copies of the local agent host profile, optional recipe and product oracle binding.
Absolute paths in these files continue to refer to the workstation’s original runtimes.
A session may continue with existing local binding files. Fixture verification checks missing
configuration recovery, independent file identity, foreign-project exclusion and signed replay.

Adoption requires an independent private checkout at the exact source commit,
matching Git tree, readable required assets, locally bound proof tools and a verified ordinary
session route. The host treats a missing asset as an input to a specific action. An independent
file read can proceed while an action with unknown dependencies reports the missing object.
