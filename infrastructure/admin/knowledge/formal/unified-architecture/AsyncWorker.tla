----------------------------- MODULE AsyncWorker -----------------------------
EXTENDS Naturals, FiniteSets

CONSTANT Fault
VARIABLES phase, admitted, attempts, active, taskCurrent, ownerPaused,
          proof, success, polled, crashed, missing
vars == <<phase, admitted, attempts, active, taskCurrent, ownerPaused,
          proof, success, polled, crashed, missing>>

Slots == {1, 2}
Failures == {"blocked", "interrupted", "cancelled", "revision-requested"}
Terminal == Failures \cup {"pending-review", "stale"}
Init == /\ phase = "absent" /\ admitted = FALSE /\ attempts = 0
        /\ missing = {}
        /\ active = {} /\ taskCurrent = TRUE /\ ownerPaused = FALSE
        /\ proof = FALSE /\ success = FALSE /\ polled = "unread" /\ crashed = FALSE

Admit == /\ ~admitted /\ admitted' = TRUE
         /\ UNCHANGED <<phase, attempts, active, taskCurrent, ownerPaused, proof, success, polled>>

CanSubmit == taskCurrent /\ ~ownerPaused /\ phase = "absent"
Submit == /\ CanSubmit /\ (Fault # "receipt-before-submit" \/ proof)
          /\ (Fault # "admission-before-intent" \/ admitted)
          /\ phase' = "queued" /\ attempts' = 1
          /\ UNCHANGED <<admitted, active, taskCurrent, ownerPaused, proof, success, polled>>

Claim(slot) == /\ admitted /\ taskCurrent /\ missing = {} /\ ~ownerPaused /\ slot \notin active
               /\ (phase = "queued" \/ (Fault = "double-claim" /\ phase = "running"))
               /\ phase' = "running" /\ active' = active \cup {slot}
               /\ UNCHANGED <<admitted, attempts, taskCurrent, ownerPaused, proof, success, polled>>

\* Starting inference requires native W4 admission. The durable intent
\* itself grants no edit permission. A crash before or after claim can
\* be reconciled to interrupted. No model step presumes a solver will finish.
Block == /\ phase \in {"queued", "running"} /\ active' = {}
         /\ phase' \in {"blocked", "revision-requested"}
         /\ UNCHANGED <<admitted, attempts, taskCurrent, ownerPaused, proof, success, polled>>
Crash == /\ phase \in {"queued", "running"} /\ active' = {}
         /\ phase' = "interrupted"
         /\ UNCHANGED <<admitted, attempts, taskCurrent, ownerPaused, proof, success, polled>>
Seal == /\ phase = "running" /\ active # {} /\ taskCurrent /\ ~ownerPaused
        /\ proof' = TRUE /\ success' = TRUE /\ phase' = "pending-review" /\ active' = {}
        /\ UNCHANGED <<admitted, attempts, taskCurrent, ownerPaused, polled>>
ForgedSeal == /\ Fault = "trust-running-receipt" /\ phase = "interrupted" /\ ~proof
              /\ phase' = "pending-review" /\ success' = TRUE
              /\ UNCHANGED <<admitted, attempts, active, taskCurrent, ownerPaused, proof, polled>>

Pause == /\ ~ownerPaused /\ ownerPaused' = TRUE
         /\ phase' = IF phase \in {"queued", "running"} THEN "cancelled" ELSE phase
         /\ active' = {}
         /\ UNCHANGED <<admitted, attempts, taskCurrent, proof, success, polled>>
Resume == /\ ownerPaused /\ ownerPaused' = FALSE
          /\ UNCHANGED <<phase, admitted, attempts, active, taskCurrent, proof, success, polled>>
Stale == /\ taskCurrent /\ phase \in {"queued", "running"}
         /\ taskCurrent' = FALSE /\ phase' = "stale" /\ active' = {}
         /\ UNCHANGED <<admitted, attempts, ownerPaused, proof, success, polled>>

\* A ticket fixes the task bytes and runtime inputs. An observed stale result can
\* instead come from a missing or temporarily inapplicable current selection.
\* Each guard is verified in the selected private runtime against that same ticket.
ScopeChecks == {"private-route-and-pins", "checkout-head-and-branch",
                "approved-selector-and-receipt", "journal-pair"}
LoseScope(check) ==
    /\ taskCurrent /\ check \in ScopeChecks \ missing /\ phase \in {"queued", "running", "stale"}
    /\ missing' = missing \cup {check} /\ phase' = "stale" /\ active' = {} /\ admitted' = FALSE
    /\ UNCHANGED <<attempts, taskCurrent, ownerPaused, proof, success, polled, crashed>>
RestoreScope(check) ==
    /\ phase = "stale" /\ check \in missing /\ missing' = missing \ {check}
    /\ UNCHANGED <<phase, admitted, attempts, active, taskCurrent, ownerPaused, proof, success, polled, crashed>>

Retry == /\ (phase \in Failures \/ (phase = "stale" /\ (missing = {} \/ Fault = "partial-restore")))
         /\ attempts = 1 /\ ~ownerPaused /\ (taskCurrent \/ Fault = "retry-stale")
         /\ phase' = "queued" /\ attempts' = 2 /\ proof' = FALSE /\ success' = FALSE
         /\ UNCHANGED <<admitted, active, taskCurrent, ownerPaused, polled>>

\* Status is a read of this ticket by its owner. It never delivers a
\* terminal result for queued/running, and it cannot create a new attempt.
Poll == /\ phase # "absent" /\ (Fault # "status-needs-plan" \/ admitted) /\ polled' = phase
        /\ UNCHANGED <<phase, admitted, attempts, active, taskCurrent, ownerPaused, proof, success, crashed, missing>>

RepeatSubmit == /\ phase # "absent" /\ taskCurrent /\ ~ownerPaused
                /\ attempts' = IF Fault = "implicit-retry" /\ attempts = 1 THEN 2 ELSE attempts
                /\ UNCHANGED <<phase, admitted, active, taskCurrent, ownerPaused, proof, success, polled>>
Revoke == /\ admitted /\ admitted' = FALSE
          /\ UNCHANGED <<phase, attempts, active, taskCurrent, ownerPaused, proof, success, polled>>
CoreNext ==
        \/ /\ (Admit \/ Revoke \/ Submit \/ RepeatSubmit \/ (\E slot \in Slots: Claim(slot))
               \/ Block \/ Seal \/ ForgedSeal \/ Pause \/ Resume \/ Stale \/ Retry \/ Poll)
           /\ UNCHANGED crashed
        \/ /\ Crash /\ crashed' = TRUE
Next == \/ CoreNext /\ UNCHANGED missing
        \/ \E check \in ScopeChecks: LoseScope(check) \/ RestoreScope(check)

Spec == Init /\ [][Next]_vars /\ WF_vars(Poll)

TypeOK == /\ phase \in {"absent", "queued", "running"} \cup Terminal
          /\ missing \subseteq ScopeChecks
          /\ active \subseteq Slots /\ attempts \in 0..2
          /\ polled \in {"unread", "queued", "running"} \cup Terminal
SingleClaim == Cardinality(active) <= 1
SubmissionReachable == CanSubmit => ENABLED Submit
NoStaleRestart == ~taskCurrent => phase \notin {"queued", "running"}
NoPartialRestoredRetry == (phase = "stale" /\ missing # {}) => ~ENABLED Retry
RestoredRetryReachable ==
    (phase = "stale" /\ attempts = 1 /\ taskCurrent /\ missing = {} /\ ~ownerPaused) => ENABLED Retry
SealedSuccess == (phase = "pending-review" \/ success) => proof
StopReleasesWorker == ownerPaused => active = {}
RetryReachable == (phase = "interrupted" /\ attempts = 1 /\ taskCurrent /\ ~ownerPaused) => ENABLED Retry
NoInferenceWithoutAdmission == ~admitted => ~(\E slot \in Slots: ENABLED Claim(slot))
FinalResultReadable == [](phase = "pending-review" => <>(polled = "pending-review"))
StatusReachable == phase # "absent" => ENABLED Poll
DuplicateDoesNotClaim == ~ENABLED (RepeatSubmit /\ attempts' # attempts)
NoRetriedWitness == ~(crashed /\ phase = "pending-review" /\ attempts = 2 /\ polled = "pending-review")
NoRestoredWitness == ~(phase = "pending-review" /\ attempts = 2 /\ polled = "stale")

=============================================================================
