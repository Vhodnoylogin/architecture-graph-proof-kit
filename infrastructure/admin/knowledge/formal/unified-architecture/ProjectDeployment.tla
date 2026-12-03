------------------------ MODULE ProjectDeployment ------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANT Fault

PCs == 1..2
Genesis == 1..2
Edits == 3..4
Successors == 6..7
Foreign == 5
AllSnapshots == Genesis \cup Edits \cup Successors \cup {Foreign}
NoRef == 0
Candidate(pc) == pc + 2
Successor(snapshot) == snapshot + 3
InitialGit(pc) == pc + 10
Owner(snapshot) == IF snapshot = Foreign THEN "other" ELSE "project"

VARIABLES repo, writers, reader
vars == <<repo, writers, reader>>

EmptyReader ==
    [phase |-> "idle", project |-> "project", selected |-> NoRef,
     observedPin |-> NoRef, git |-> NoRef, dolt |-> NoRef,
     common |-> NoRef, journal |-> NoRef]

EmptyReadback == [tip |-> NoRef, pin |-> NoRef]

Init ==
    /\ repo = [main |-> 1, heldMain |-> NoRef, genesis |-> NoRef,
               reservedGit |-> NoRef, createdGit |-> NoRef, genesisSource |-> NoRef,
               head |-> NoRef, nativeTip |-> NoRef,
               uploaded |-> {}, verified |-> {}, published |-> {}]
    /\ writers = [pc \in PCs |-> [selectedMain |-> NoRef, base |-> NoRef, receipt |-> "none",
                                  lostAcceptedReply |-> FALSE, readback |-> EmptyReadback]]
    /\ reader = EmptyReader

ReleaseMain ==
    /\ repo.main = 1
    /\ repo' = [repo EXCEPT !.main = 2]
    /\ UNCHANGED <<writers, reader>>

PrepareGenesis(pc) ==
    /\ repo.head = NoRef
    /\ writers[pc].selectedMain = NoRef
    /\ writers' = [writers EXCEPT ![pc].selectedMain = repo.main]
    /\ UNCHANGED <<repo, reader>>

\* A tag identifies the exact initial Git commit. That immutable commit
\* records a selected main base and the initial native checkpoint.
Reserve(pc) ==
    /\ writers[pc].selectedMain # NoRef
    /\ repo.genesis = NoRef \/ (repo.head = NoRef /\ Fault = "no-reservation-lease")
    /\ repo' = [repo EXCEPT !.genesis = pc, !.reservedGit = InitialGit(pc),
                            !.heldMain = writers[pc].selectedMain]
    /\ UNCHANGED <<writers, reader>>

Upload(snapshot) ==
    /\ snapshot \notin repo.uploaded
    /\ repo' = [repo EXCEPT !.uploaded = @ \cup {snapshot}, !.nativeTip = snapshot]
    /\ UNCHANGED <<writers, reader>>

UploadGenesis(pc) ==
    /\ repo.genesis # NoRef
    /\ repo.head = NoRef
    /\ writers[pc].selectedMain # NoRef
    /\ pc = repo.genesis \/ Fault = "two-genesis"
    /\ Upload(IF Fault = "two-genesis" THEN pc ELSE repo.genesis)

ReadBack(snapshot) ==
    /\ snapshot \in repo.uploaded \ repo.verified
    /\ repo' = [repo EXCEPT !.verified = @ \cup {snapshot}]
    /\ UNCHANGED <<writers, reader>>

CreateBranch ==
    /\ repo.genesis # NoRef
    /\ repo.head = NoRef \/ Fault = "no-first-lease"
    /\ repo.genesis \in repo.verified
    /\ repo' = [repo EXCEPT !.head = repo.genesis,
                            !.published = @ \cup {repo.genesis},
                            !.createdGit = IF Fault = "wrong-reserved-git"
                                           THEN InitialGit(3 - repo.genesis)
                                           ELSE repo.reservedGit,
                            !.genesisSource = IF Fault = "create-from-moving-main"
                                             THEN repo.main ELSE repo.heldMain]
    /\ UNCHANGED <<writers, reader>>

Prepare(pc) ==
    /\ repo.head \in Genesis
    /\ writers[pc].base = NoRef
    /\ writers' = [writers EXCEPT ![pc].base = repo.head]
    /\ UNCHANGED <<repo, reader>>

UploadUpdate(pc) ==
    /\ writers[pc].base # NoRef
    /\ Upload(Candidate(pc))

SendUpdate(pc, loseReply) ==
    LET snapshot == Candidate(pc)
        accepted == writers[pc].base = repo.head \/ Fault = "no-lease"
    IN
    /\ writers[pc].base # NoRef
    /\ writers[pc].receipt = "none"
    /\ snapshot \in repo.verified \/ Fault = "git-first"
    /\ repo' = IF accepted
                THEN [repo EXCEPT !.head = snapshot, !.published = @ \cup {snapshot}]
                ELSE repo
    /\ writers' = [writers EXCEPT ![pc].receipt =
                    IF loseReply THEN "unknown"
                    ELSE IF accepted THEN "confirmed" ELSE "conflict",
                    ![pc].lostAcceptedReply = @ \/ (loseReply /\ accepted)]
    /\ UNCHANGED reader

TimeoutBeforeWrite(pc) ==
    /\ writers[pc].base # NoRef
    /\ writers[pc].receipt = "none"
    /\ Candidate(pc) \in repo.verified
    /\ writers' = [writers EXCEPT ![pc].receipt =
                    IF Fault = "claim-unknown-success" THEN "confirmed" ELSE "unknown"]
    /\ UNCHANGED <<repo, reader>>

\* An accepted update can be followed by a separate writer's fast-forward
\* before the first writer reads back its lost reply.
UploadSuccessor ==
    /\ repo.head \in Edits
    /\ Upload(Successor(repo.head))

PublishSuccessor ==
    LET snapshot == Successor(repo.head)
    IN
    /\ repo.head \in Edits
    /\ snapshot \in repo.verified
    /\ repo' = [repo EXCEPT !.head = snapshot, !.published = @ \cup {snapshot}]
    /\ UNCHANGED <<writers, reader>>

ObservedAncestor(snapshot, tip) == snapshot = tip \/ tip = Successor(snapshot)

Resolve(pc, observedPin) ==
    LET sent == Candidate(pc)
        ancestry == IF Fault = "ack-tip-only" THEN sent = repo.head
                    ELSE IF Fault = "ack-pin-only" THEN TRUE
                    ELSE ObservedAncestor(sent, repo.head)
        validPin == observedPin = sent /\ sent \in repo.uploaded
        acknowledged == ancestry /\ (validPin \/ Fault = "ack-without-exact-pin")
    IN
    /\ writers[pc].receipt = "unknown"
    /\ writers' = [writers EXCEPT ![pc].receipt =
                    IF acknowledged THEN "confirmed"
                    ELSE IF ancestry THEN "unknown"
                    ELSE IF writers[pc].base = repo.head THEN "none" ELSE "conflict",
                    ![pc].readback =
                        IF acknowledged THEN [tip |-> repo.head, pin |-> observedPin] ELSE @]
    /\ UNCHANGED <<repo, reader>>

\* The other project has a previously published immutable snapshot. Real
\* branch selection can choose the active snapshot or any retained Git commit.
CanObserve(project, snapshot) ==
    IF project = "project"
    THEN snapshot \in repo.published \/ (snapshot = NoRef /\ repo.head = NoRef)
    ELSE snapshot = Foreign

\* The snapshot number is an abstraction of an immutable Git commit identity
\* and its Dolt hash. The two values travel separately in the restore protocol.
Pin(snapshot) == snapshot
Archived(snapshot) == snapshot \in repo.published \cup {Foreign}
ReachableDolt(snapshot) == snapshot \in repo.uploaded \cup {Foreign}
SharedAt(snapshot) == IF snapshot = Foreign THEN 1 ELSE repo.genesisSource

Observe(project, snapshot, observedPin) ==
    /\ reader.phase = "idle"
    /\ CanObserve(project, snapshot)
    /\ reader' = [EmptyReader EXCEPT !.phase = "observed", !.project = project,
                                     !.selected = snapshot, !.observedPin = observedPin]
    /\ UNCHANGED <<repo, writers>>

FinishRead ==
    LET g == reader.selected
        pin == reader.observedPin
        valid == /\ Archived(g)
                 /\ Owner(g) = reader.project
                 /\ pin = Pin(g)
                 /\ ReachableDolt(pin)
        selectedDolt == IF Fault = "attach-tip" /\ reader.project = "project"
                        THEN repo.nativeTip ELSE pin
        useMain == Fault = "attach-main"
    IN
    /\ reader.phase = "observed"
    /\ reader' = IF valid
                 THEN [reader EXCEPT !.phase = "ready",
                          !.git = IF useMain THEN NoRef ELSE g,
                          !.dolt = selectedDolt,
                          !.common = IF useMain THEN repo.main ELSE SharedAt(g),
                          !.journal = IF useMain THEN NoRef ELSE g]
                 ELSE [reader EXCEPT !.phase =
                          IF Fault = "empty-on-error" THEN "ready" ELSE "error"]
    /\ UNCHANGED <<repo, writers>>

ResetRead ==
    /\ reader.phase \in {"ready", "error"}
    /\ reader' = EmptyReader
    /\ UNCHANGED <<repo, writers>>

ObserveProject ==
    \E project \in {"project", "other"}, snapshot \in {NoRef} \cup AllSnapshots :
        \E pin \in {NoRef, snapshot, IF project = "project" THEN Foreign ELSE 1} :
            Observe(project, snapshot, pin)

Next ==
    \/ ReleaseMain
    \/ \E pc \in PCs : PrepareGenesis(pc) \/ Reserve(pc) \/ UploadGenesis(pc) \/ Prepare(pc)
                        \/ UploadUpdate(pc) \/ TimeoutBeforeWrite(pc)
                        \/ \E pin \in {NoRef, Candidate(pc), repo.head, Foreign} : Resolve(pc, pin)
                        \/ \E lose \in BOOLEAN : SendUpdate(pc, lose)
    \/ \E snapshot \in Genesis \cup Edits \cup Successors : ReadBack(snapshot)
    \/ CreateBranch
    \/ UploadSuccessor
    \/ PublishSuccessor
    \/ ObserveProject
    \/ FinishRead
    \/ ResetRead

Spec == Init /\ [][Next]_vars

OneGenesis == Cardinality(repo.uploaded \cap Genesis) <= 1
GenesisMatchesReservation == repo.uploaded \cap Genesis \subseteq {repo.genesis}
CreationFromMain == repo.head = NoRef \/ repo.genesisSource = repo.heldMain
InitialGitMatchesReservation ==
    /\ repo.reservedGit = NoRef \/ repo.reservedGit = InitialGit(repo.genesis)
    /\ repo.createdGit \in {NoRef, repo.reservedGit}

RecoverableHistory ==
    /\ repo.head \in repo.published \cup {NoRef}
    /\ repo.published \subseteq repo.verified
    /\ repo.verified \subseteq repo.uploaded

CompareAndSwap == Cardinality(repo.published \cap Edits) <= 1
RetainsAcceptedUpdates ==
    \A snapshot \in repo.published \cap Edits : ObservedAncestor(snapshot, repo.head)
HonestReceipt ==
    \A pc \in PCs : writers[pc].receipt = "confirmed" => Candidate(pc) \in repo.published

HonestConflict ==
    \A pc \in PCs : writers[pc].receipt = "conflict" => Candidate(pc) \notin repo.published

ExactAcknowledgement ==
    \A pc \in PCs :
        LET observed == writers[pc].readback
            sent == Candidate(pc)
        IN observed # EmptyReadback =>
            /\ ObservedAncestor(sent, observed.tip)
            /\ observed.pin = sent
            /\ sent \in repo.uploaded

ExactAttachment ==
    reader.phase = "ready" =>
       /\ reader.selected \in AllSnapshots
       /\ reader.selected = reader.git
       /\ Owner(reader.selected) = reader.project
       /\ reader.dolt = Pin(reader.selected)
       /\ reader.common = SharedAt(reader.selected)
       /\ reader.journal = reader.selected

ReadChangesNoServer ==
    [] [reader' = reader \/ UNCHANGED <<repo, writers>>]_vars

\* Negating these scenarios asks TLC for positive execution witnesses.
NoLostReplyRecoveryWitness ==
    ~(\E pc \in PCs : /\ reader.phase = "ready"
                      /\ reader.project = "project"
                      /\ repo.head = Candidate(pc)
                      /\ reader.git \in Genesis
                      /\ repo.main # reader.common
                      /\ writers[pc].lostAcceptedReply
                      /\ writers[pc].receipt = "confirmed")

NoAdvancedHeadRecoveryWitness ==
    ~(\E pc \in PCs : /\ repo.head = Successor(Candidate(pc))
                      /\ writers[pc].lostAcceptedReply
                      /\ writers[pc].receipt = "confirmed"
                      /\ writers[pc].readback.tip = Successor(Candidate(pc))
                      /\ writers[pc].readback.pin = Candidate(pc))

NoSelectedMainWitness ==
    ~(/\ repo.head \in Genesis
      /\ repo.genesisSource = repo.heldMain
      /\ repo.heldMain = 1
      /\ repo.main = 2
      /\ writers[3 - repo.genesis].selectedMain = 2)

NoPendingUploadRestoreWitness ==
    ~(/\ reader.phase = "ready"
      /\ reader.project = "project"
      /\ reader.git = repo.head
      /\ reader.git \in Genesis
      /\ repo.nativeTip \in Edits
      /\ repo.nativeTip \notin repo.published)

NoForeignPinRefusalWitness ==
    ~(/\ reader.phase = "error"
      /\ reader.project = "project"
      /\ reader.selected \in Genesis
      /\ reader.observedPin = Foreign)

NoConcurrentWriterRejectionWitness ==
    ~(/\ repo.head \in Edits
      /\ \E pc \in PCs : /\ writers[pc].receipt = "conflict"
                         /\ repo.head # Candidate(pc))

=============================================================================
