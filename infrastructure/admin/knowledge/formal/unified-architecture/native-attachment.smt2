; Finite model of an existing-project attachment, scoped to ARCH-01/03/05.
; Commit and revision identifiers determine immutable content. A schema token
; abstracts an exact structural comparison; it is not the outcome of attach.
; Project-revision readability is the result of a read from that project's
; transport. The local formal tool choice is a separate input.
(declare-datatypes ()
  ((GitRev Selected Current)
   (DoltRev Pinned Tip)
   (Owner Project Foreign)
   (Shape NoManifest BadManifest Common CommonGraph SubjectA SubjectAGraph SubjectB SubjectBGraph)
   (Control Safe RejectSubject LiveManifest IgnoreGraph ReadTip CreateEmpty SolverRequired IgnoreOwner
            IgnoreCommon RemoteWrite)))

(declare-fun pin (GitRev) DoltRev)
(declare-fun manifest (GitRev) Shape)
(declare-fun shape (DoltRev) Shape)
(declare-fun data-owner (DoltRev) Owner)
(declare-fun matches-common-ddl (DoltRev) Bool)
(declare-fun readable (DoltRev) Bool)
(declare-fun has-pin (GitRev) Bool)
(declare-const formal-tools Bool)
(declare-const mode Control)
(declare-const remote-before Int)

(define-fun declared-extension ((s Shape)) Bool
  (or (= s SubjectA) (= s SubjectAGraph) (= s SubjectB) (= s SubjectBGraph)))
(define-fun standard ((s Shape)) Bool (or (= s Common) (= s CommonGraph)))
(define-fun semantic-contract ((g GitRev) (r DoltRev)) Bool
  (let ((expected (manifest g)) (observed (shape r)))
    (or (and (= expected NoManifest) (standard observed))
        (and (declared-extension expected) (= expected observed)))))

; This antecedent depends solely on selected inputs and the published contract.
(define-fun valid-pair () Bool
  (and (has-pin Selected)
       (= (data-owner (pin Selected)) Project)
       (readable (pin Selected))
       (matches-common-ddl (pin Selected))
       (semantic-contract Selected (pin Selected))))

; Interpreter of abstract operations. It picks a Git-bound manifest, picks a
; Dolt revision, checks those independent inputs, and decides whether to expose
; a session. Faulty modes vary one operation.
(define-fun chosen-revision () DoltRev (ite (= mode ReadTip) Tip (pin Selected)))
(define-fun chosen-manifest () Shape (manifest (ite (= mode LiveManifest) Current Selected)))
(define-fun base-shape ((s Shape)) Shape
  (ite (= s CommonGraph) Common
  (ite (= s SubjectAGraph) SubjectA
  (ite (= s SubjectBGraph) SubjectB s))))
(define-fun compare-schema ((m Shape) (p Shape)) Bool
  (ite (= m NoManifest)
       (standard p)
       (and (distinct mode RejectSubject)
            (declared-extension m)
            (ite (= mode IgnoreGraph) (= (base-shape m) (base-shape p)) (= m p)))))
(define-fun open-session () Bool
  (and (has-pin Selected)
       (readable chosen-revision)
       (or (= mode IgnoreOwner) (= (data-owner chosen-revision) Project))
       (or (= mode IgnoreCommon) (matches-common-ddl chosen-revision))
       (compare-schema chosen-manifest (shape chosen-revision))
       (or (distinct mode SolverRequired) formal-tools)))
(define-fun return-success () Bool (or open-session (= mode CreateEmpty)))
(define-fun remote-after () Int (ite (= mode RemoteWrite) (+ remote-before 1) remote-before))

; ARCH-05's completion and integrity clauses are specified independently of
; the abstract interpreter. Completing by creating an empty store is prohibited.
(define-fun exact-attach () Bool
  (and open-session (= chosen-revision (pin Selected)) (= remote-after remote-before)))
(define-fun availability () Bool (=> valid-pair (and return-success exact-attach)))
(define-fun integrity () Bool (=> return-success (and valid-pair exact-attach)))
(define-fun no-remote-write () Bool (= remote-after remote-before))

(echo "All safe attachments satisfy availability, integrity and unchanged refs | expected unsat")
(push)
(assert (= mode Safe))
(assert (not (and availability integrity no-remote-write)))
(check-sat)
(pop)

(echo "Native combined historical checkpoint restores with formal tools disabled | expected sat")
(push)
(assert (= mode Safe))
(assert (not formal-tools))
(assert (= (pin Selected) Pinned))
(assert (= (pin Current) Tip))
(assert (= (manifest Selected) SubjectAGraph))
(assert (= (manifest Current) SubjectBGraph))
(assert (= (shape Tip) SubjectBGraph))
(assert valid-pair)
(assert return-success)
(assert exact-attach)
(check-sat)
(pop)

(echo "Baseline rejects the same available combined checkpoint | expected sat")
(push)
(assert (= mode RejectSubject))
(assert (= (manifest Selected) SubjectAGraph))
(assert valid-pair)
(assert (not availability))
(check-sat)
(pop)

(echo "Using manifest at current Git tip breaks old checkpoint restore | expected sat")
(push)
(assert (= mode LiveManifest))
(assert (= (manifest Selected) SubjectAGraph))
(assert (= (manifest Current) SubjectBGraph))
(assert valid-pair)
(assert (not availability))
(check-sat)
(pop)

(echo "Ignoring graph structure opens an invalid combined checkpoint | expected sat")
(push)
(assert (= mode IgnoreGraph))
(assert (= (manifest Selected) SubjectAGraph))
(assert (= (shape (pin Selected)) SubjectA))
(assert (not integrity))
(check-sat)
(pop)

(echo "Using Dolt tip opens a different data revision despite a matching schema | expected sat")
(push)
(assert (= mode ReadTip))
(assert (= (pin Selected) Pinned))
(assert (= (manifest Selected) SubjectAGraph))
(assert (= (shape Tip) SubjectAGraph))
(assert valid-pair)
(assert return-success)
(assert (not exact-attach))
(check-sat)
(pop)

(echo "Creating an empty store after a missing pin violates integrity | expected sat")
(push)
(assert (= mode CreateEmpty))
(assert (not (has-pin Selected)))
(assert (not integrity))
(check-sat)
(pop)

(echo "Gating attachment on formal tools blocks a valid restore | expected sat")
(push)
(assert (= mode SolverRequired))
(assert (not formal-tools))
(assert valid-pair)
(assert (not availability))
(check-sat)
(pop)

(echo "Accepting a foreign pinned revision violates integrity | expected sat")
(push)
(assert (= mode IgnoreOwner))
(assert (= (data-owner (pin Selected)) Foreign))
(assert (not integrity))
(check-sat)
(pop)

(echo "Trusting a project fingerprint after common DDL drift violates integrity | expected sat")
(push)
(assert (= mode IgnoreCommon))
(assert (= (manifest Selected) SubjectAGraph))
(assert (not (matches-common-ddl (pin Selected))))
(assert (not integrity))
(check-sat)
(pop)

(echo "Writing origin refs during valid attachment violates the contract | expected sat")
(push)
(assert (= mode RemoteWrite))
(assert valid-pair)
(assert (not availability))
(assert (not no-remote-write))
(check-sat)
(pop)
