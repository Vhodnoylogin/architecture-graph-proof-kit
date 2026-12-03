(set-option :produce-models true)
(set-logic ALL)

; Opaque project identity, exact commit/content identities and canonical names.
(declare-sort ProjectId 0)
(declare-datatypes ()
  ((Ref
     (MainRef)
     (ProjectRef (project-id ProjectId))
     (DoltRef (dolt-id ProjectId))
     (RequestRef (request-id Int))
     (OtherRef (other-id Int)))
   (Path
     (SharedPath (shared-path-id Int))
     (JournalPath (journal-owner ProjectId) (journal-path-id Int))
     (OtherPath (other-path-id Int)))
   (Entry
     (Absent)
     (Blob (blob-id Int) (file-mode Int)))
   (Pin
     (NoPin)
     (DoltPin (pin-owner ProjectId) (pin-revision Int)))
   (Tip
     (NoTip)
     (AtCommit (tip-commit Int)))))

(define-sort Tree () (Array Int Entry))
(define-sort Journals () (Array ProjectId Tree))
(define-sort Refs () (Array Ref Tip))
(define-sort Retention () (Array Tip Bool))

(declare-datatypes ()
  ((Workspace
     (WorkspaceState
       (active ProjectId)
       (checked-out Ref)
       (shared Tree)
       (journals Journals)
       (data-pin Pin)))))

(define-fun bound ((state Workspace)) Bool
  (= (checked-out state) (ProjectRef (active state))))

(define-fun present ((state Workspace) (path Path)) Bool
  (ite ((_ is SharedPath) path)
       (not (= Absent (select (shared state) (shared-path-id path))))
       (and ((_ is JournalPath) path)
            (not (= Absent
                    (select (select (journals state) (journal-owner path))
                            (journal-path-id path)))))))

(define-fun can-project-open ((state Workspace) (path Path)) Bool
  (and (bound state) (present state path)
       (or ((_ is SharedPath) path)
           (and ((_ is JournalPath) path)
                (= (active state) (journal-owner path))))))

; Normal project writes address the active journal. Release tooling has its
; separate authority check for writes to the common tree.
(define-fun edit-journal ((state Workspace) (path Path) (entry Entry)) Workspace
  (ite (and (bound state) ((_ is JournalPath) path)
            (= (journal-owner path) (active state)))
       (WorkspaceState (active state) (checked-out state) (shared state)
         (store (journals state) (active state)
           (store (select (journals state) (active state))
                  (journal-path-id path) entry))
         (data-pin state))
       state))

(define-fun can-project-switch ((state Workspace) (target Ref)) Bool
  (= target (ProjectRef (active state))))

(define-fun can-project-use-pin ((state Workspace) (target Ref)) Bool
  (and (bound state)
       ((_ is DoltPin) (data-pin state))
       (= target (DoltRef (active state)))
       (= (pin-owner (data-pin state)) (dolt-id target))))

; A release candidate is an arbitrary tree after the merge attempt.
; The authority, review, conflict and lease inputs come from external checks.
(define-fun delivery
  ((before Workspace) (candidate Workspace)
   (authorized Bool) (released Bool) (conflict Bool)
   (expected-head Tip) (current-head Tip) (enforce-scope Bool)) Workspace
  (ite
    (and (bound before)
         authorized released (not conflict)
         ((_ is AtCommit) expected-head)
         (= expected-head current-head)
         (or (not enforce-scope)
             (and (= (active candidate) (active before))
                  (= (checked-out candidate) (checked-out before))
                  (= (select (journals candidate) (active before))
                     (select (journals before) (active before)))
                  (= (data-pin candidate) (data-pin before)))))
    candidate
    before))

; The approval binds both exact ref and exact reviewed commit. A retention
; certificate certifies that this commit can be recovered independently.
; enforce-current-retention models a certificate guaranteed to remain valid
; through deletion, or a retention check atomic with the deletion.
(define-fun cleanup
  ((remote Refs) (target Ref) (reviewed-ref Ref) (expected-tip Tip)
   (owner-approved Bool) (reviewed-retention Retention) (current-retention Retention)
   (enforce-kind Bool) (enforce-lease Bool) (enforce-current-retention Bool)) Refs
  (ite
    (and owner-approved
         (= target reviewed-ref)
         ((_ is AtCommit) expected-tip)
         (select reviewed-retention expected-tip)
         (or (not enforce-kind) ((_ is RequestRef) target))
         (or (not enforce-lease) (= (select remote target) expected-tip))
         (or (not enforce-current-retention) (select current-retention expected-tip)))
    (store remote target NoTip)
    remote))

(declare-const p ProjectId)
(declare-const q ProjectId)
(declare-const state Workspace)
(declare-const candidate Workspace)
(declare-const target Ref)
(declare-const reviewed-ref Ref)
(declare-const observer Ref)
(declare-const pathix Int)
(declare-const expected Tip)
(declare-const actual Tip)
(declare-const remote Refs)
(declare-const reviewed-retention Retention)
(declare-const current-retention Retention)
(declare-const authority Bool)
(declare-const released Bool)
(declare-const conflict Bool)

(define-fun after-delivery () Workspace
  (delivery state candidate authority released conflict expected actual true))

(define-fun after-cleanup () Refs
  (cleanup remote target reviewed-ref expected authority
           reviewed-retention current-retention true true true))

(echo "S1 | foreign journal cannot be opened even if present | expected unsat")
(push)
(assert (distinct p (active state)))
(assert (present state (JournalPath p pathix)))
(assert (can-project-open state (JournalPath p pathix)))
(check-sat)
(pop)

(echo "S2 | cannot select a foreign work branch or operate from the wrong checkout | expected unsat")
(push)
(assert
  (or (and (distinct p (active state)) (can-project-switch state (ProjectRef p)))
      (and (not (bound state)) (can-project-open state (SharedPath pathix)))))
(check-sat)
(pop)

(echo "S3 | successful pin use requires both native ref and pin owner to match the active project | expected unsat")
(push)
(assert (can-project-use-pin state target))
(assert (or (distinct target (DoltRef (active state)))
            (distinct (pin-owner (data-pin state)) (active state))))
(check-sat)
(pop)

(echo "S4 | a normal project record edit leaves every foreign journal unchanged | expected unsat")
(push)
(assert (distinct p (active state)))
(assert (distinct (select (journals state) p)
                  (select (journals (edit-journal state (JournalPath q pathix) (Blob 41 100644))) p)))
(check-sat)
(pop)

(echo "S5 | one workspace can physically contain two journals while opening only its own and shared | expected sat")
(push)
(assert (distinct p q))
(assert (= p (active state)))
(assert (can-project-open state (SharedPath 1)))
(assert (can-project-open state (JournalPath p 1)))
(assert (present state (JournalPath q 1)))
(assert (not (can-project-open state (JournalPath q 1))))
(assert (= (data-pin state) (DoltPin p 2)))
(assert (can-project-use-pin state (DoltRef p)))
(assert (distinct state (edit-journal state (JournalPath p 2) (Blob 41 100644))))
(check-sat)
(get-value ((bound state) (present state (JournalPath q 1))
            (can-project-open state (JournalPath p 1))
            (can-project-open state (JournalPath q 1))
            (can-project-use-pin state (DoltRef p))))
(pop)

(echo "M1 | using physical presence as the only path check exposes the foreign journal | expected sat")
(push)
(assert (bound state))
(assert (distinct p (active state)))
(assert (present state (JournalPath p pathix)))
(assert (not (can-project-open state (JournalPath p pathix))))
(check-sat)
(get-value ((present state (JournalPath p pathix))
            (can-project-open state (JournalPath p pathix))))
(pop)

(echo "D1 | common delivery never changes active journal entries, pin, or scope | expected unsat")
(push)
(assert (or (distinct (active after-delivery) (active state))
            (distinct (checked-out after-delivery) (checked-out state))
            (distinct (select (journals after-delivery) (active state))
                      (select (journals state) (active state)))
            (distinct (data-pin after-delivery) (data-pin state))))
(check-sat)
(pop)

(echo "D2 | unauthorized, unreviewed, conflicted, or stale delivery is a no-op | expected unsat")
(push)
(assert (or (not authority) (not released) conflict (distinct expected actual)))
(assert (distinct after-delivery state))
(check-sat)
(pop)

(echo "D3 | an authorized release may update shared files and include a passive foreign file | expected sat")
(push)
(assert (distinct p q))
(assert (= (active state) p))
(assert (not (present state (JournalPath q 1))))
(assert (present candidate (JournalPath q 1)))
(assert (distinct (shared candidate) (shared state)))
(assert (= after-delivery candidate))
(assert (present after-delivery (JournalPath q 1)))
(assert (not (can-project-open after-delivery (JournalPath q 1))))
(check-sat)
(get-value ((= after-delivery state)
            (present state (JournalPath q 1))
            (present after-delivery (JournalPath q 1))
            (can-project-open after-delivery (JournalPath q 1))
            (= (data-pin after-delivery) (data-pin state))))
(pop)

(echo "M2 | unchecked candidate from main can overwrite its recipient's own journal | expected sat")
(push)
(assert (= (data-pin candidate) (data-pin state)))
(assert (distinct (select (journals candidate) (active state))
                  (select (journals state) (active state))))
(assert (= (delivery state candidate authority released conflict expected actual false)
           candidate))
(assert (= after-delivery state))
(check-sat)
(get-value ((= after-delivery candidate)
            (= (delivery state candidate authority released conflict expected actual false)
               candidate)))
(pop)

(echo "L1 | successful cleanup requires an approved retained request at the exact tip | expected unsat")
(push)
(assert (distinct after-cleanup remote))
(assert
  (or (not authority)
      (not ((_ is RequestRef) target))
      (distinct target reviewed-ref)
      (distinct (select remote target) expected)
      (not (select reviewed-retention expected))
      (not (select current-retention expected))))
(check-sat)
(pop)

(echo "L2 | cleanup cannot affect any other ref or modify a working or native project ref | expected unsat")
(push)
(assert
  (or (and (distinct target observer)
           (distinct (select after-cleanup observer) (select remote observer)))
      (distinct (select after-cleanup (ProjectRef p)) (select remote (ProjectRef p)))
      (distinct (select after-cleanup (DoltRef p)) (select remote (DoltRef p)))))
(check-sat)
(pop)

(echo "L3 | a reviewed, retained, exact-tip request can be deleted with working and native refs present | expected sat")
(push)
(assert (= target (RequestRef 1)))
(assert (= (select remote target) (AtCommit 30)))
(assert (= (select remote (ProjectRef p)) (AtCommit 10)))
(assert (= (select remote (DoltRef p)) (AtCommit 20)))
(assert (= (select after-cleanup target) NoTip))
(assert (distinct after-cleanup remote))
(check-sat)
(get-value ((select remote target)
            (select after-cleanup target)
            (select after-cleanup (ProjectRef p))
            (select after-cleanup (DoltRef p))))
(pop)

(echo "M3 | dropping the exact lease deletes unseen work added after approval | expected sat")
(push)
(assert (= expected (AtCommit 30)))
(assert (= (select remote target) (AtCommit 31)))
(assert (not (select current-retention (AtCommit 31))))
(assert (= after-cleanup remote))
(assert (= NoTip (select (cleanup remote target reviewed-ref expected authority
                       reviewed-retention current-retention true false true) target)))
(check-sat)
(get-value (expected (select remote target) (select after-cleanup target)
            (select (cleanup remote target reviewed-ref expected authority
                     reviewed-retention current-retention true false true) target)))
(pop)

(echo "M4 | dropping ref-kind validation can delete the native Dolt ref | expected sat")
(push)
(assert (= target (DoltRef p)))
(assert (= (select remote target) (AtCommit 20)))
(assert (= after-cleanup remote))
(assert (= NoTip (select (cleanup remote target reviewed-ref expected authority
                       reviewed-retention current-retention false true true) target)))
(check-sat)
(get-value ((select remote target) (select after-cleanup target)
            (select (cleanup remote target reviewed-ref expected authority
                     reviewed-retention current-retention false true true) target)))
(pop)

(echo "M5 | a retention check done only at review can become stale even when the target tip stays the same | expected sat")
(push)
(assert (= expected (AtCommit 30)))
(assert (= (select remote target) expected))
(assert (select reviewed-retention expected))
(assert (not (select current-retention expected)))
(assert (= after-cleanup remote))
(assert (= NoTip (select (cleanup remote target reviewed-ref expected authority
                       reviewed-retention current-retention true true false) target)))
(check-sat)
(get-value ((select reviewed-retention expected) (select current-retention expected)
            (select remote target) (select after-cleanup target)
            (select (cleanup remote target reviewed-ref expected authority
                     reviewed-retention current-retention true true false) target)))
(pop)

(exit)
