; ARCH-08 to ARCH-10 (partial): shared claim status, proof applicability,
; immutable evidence, and independence from the local verification mode.
; The Int identities are symbolic, not a finite enumeration.
(set-option :produce-models true)
(set-logic ALL)

(declare-datatype Mode ((autoReady) (autoUnavailable) (off)))
(declare-datatype Outcome ((proved) (disproved) (inconclusive)))
(declare-datatype Status ((missing) (pending) (reliable) (counterexample) (disputed)))
(declare-datatype Fact ((absent) (fact (inputs Int) (scope Int) (statement Int))))
(declare-datatype Key ((key (claimId Int) (inputId Int) (scopeId Int) (statementId Int))))
(declare-datatype Evidence
  ((noEvidence) (receipt (subject Key) (outcome Outcome) (accepted Bool))))
(declare-datatype Pointers ((pointers (proofId Int) (counterexampleId Int))))
(declare-datatype Store ((storeState (facts (Array Int Fact))
                                    (index (Array Key Pointers))
                                    (ledger (Array Int Evidence))
                                    (nextId Int))))
(declare-datatype View ((view (text Fact) (status Status)
                             (proof Evidence) (counterEvidence Evidence))))

(define-fun initial () Store
  (storeState ((as const (Array Int Fact)) absent)
              ((as const (Array Key Pointers)) (pointers 0 0))
              ((as const (Array Int Evidence)) noEvidence)
              1))

(define-fun factKey ((c Int) (f Fact)) Key
  (key c (inputs f) (scope f) (statement f)))

; Edits affect only the claim table. Evidence stays immutable.
(define-fun saveFact ((s Store) (c Int) (f Fact)) Store
  (storeState (store (facts s) c f) (index s) (ledger s) (nextId s)))

; Result is the externally produced receipt. Acceptance includes
; validating provenance, result integrity and model correspondence.
; Unknown/inapplicable receipts may be retained but do not displace evidence.
(define-fun appendReceipt ((s Store) (r Evidence)) Store
  (let ((previous (select (index s) (subject r)))
        (id (nextId s)))
    (storeState
      (facts s)
      (ite (accepted r)
           (store (index s) (subject r)
             (pointers
               (ite (= (outcome r) proved) id (proofId previous))
               (ite (= (outcome r) disproved) id (counterexampleId previous))))
           (index s))
      (store (ledger s) id r)
      (+ id 1))))

(define-fun runFormal ((s Store) (m Mode) (r Evidence) (after Store)) Bool
  (and (= m autoReady)
       (> (nextId s) 0)
       ((_ is receipt) r)
       (= after (appendReceipt s r))))

; Recheck exact applicability at read time. A wrong pointer cannot promote
; the current claim even when it references a successful accepted result.
(define-fun usable ((r Evidence) (k Key) (result Outcome)) Bool
  (and ((_ is receipt) r)
       (= (subject r) k)
       (= (outcome r) result)
       (accepted r)))

; Ordinary reads take a shared snapshot and the claim ID, and only use
; stored records. The local mode has no effect on the data they return.
(define-fun readFact ((s Store) (c Int) (m Mode)) View
  (let ((f (select (facts s) c)))
    (ite (= f absent)
         (view absent missing noEvidence noEvidence)
         (let ((k (factKey c f)))
           (let ((p (select (index s) k)))
             (let ((pr (select (ledger s) (proofId p)))
                   (ce (select (ledger s) (counterexampleId p))))
               (let ((hasPr (and (> (proofId p) 0) (usable pr k proved)))
                     (hasCe (and (> (counterexampleId p) 0) (usable ce k disproved))))
                 (view f
                   (ite hasPr (ite hasCe disputed reliable)
                              (ite hasCe counterexample pending))
                   (ite hasPr pr noEvidence)
                   (ite hasCe ce noEvidence)))))))))

(define-fun pendingCheck ((s Store) (c Int)) Bool
  (= (status (readFact s c off)) pending))

; Symbolic revisions and identities allow local one-step checks under
; arbitrary relevant state satisfying the stated guard.
(declare-const s Store)
(declare-const t Store)
(declare-const c Int)
(declare-const q Int)
(declare-const ver Int)
(declare-const ver2 Int)
(declare-const area Int)
(declare-const body Int)
(declare-const modeA Mode)
(declare-const modeB Mode)
(declare-const priorEvidenceId Int)
(declare-const artifact Evidence)
(define-fun current () Fact (fact ver area body))
(define-fun edited () Fact (fact ver2 area body))
(define-fun pass () Evidence (receipt (factKey c current) proved true))
(define-fun fail () Evidence (receipt (factKey c current) disproved true))
(define-fun undecided () Evidence
  (receipt (factKey c current) inconclusive true))
(define-fun withFact () Store (saveFact initial c current))
(define-fun withProof () Store (appendReceipt withFact pass))
(define-fun afterEdit () Store (saveFact withProof c edited))

(echo "W1 SAT - PC A in off saves a pending statement; PC B verifies and A reads the same proof in off")
(push)
(assert (runFormal withFact autoReady pass t))
(assert (= (text (readFact withFact c off)) current))
(assert (pendingCheck withFact c))
(assert (= (status (readFact t c off)) reliable))
(assert (= (proof (readFact t c off)) pass))
(assert (= (readFact t c off) (readFact t c autoUnavailable)))
(check-sat)
(get-value ((status (readFact withFact c off))
            (status (readFact t c off))
            (status (readFact t c autoUnavailable))))
(pop)

(echo "P1 UNSAT - a fixed shared snapshot yields different visible facts, trust or receipts across modes")
(push)
(assert (distinct modeA modeB))
(assert (distinct (readFact s c modeA) (readFact s c modeB)))
(check-sat)
(pop)

(echo "P2 UNSAT - a formal receipt is created by the routine in off or autoUnavailable")
(push)
(assert (distinct modeA autoReady))
(assert (runFormal s modeA artifact t))
(check-sat)
(pop)

(echo "P3 UNSAT - reliable status with missing, mismatched, unsuccessful or unaccepted proof receipt")
(push)
(define-fun chosenView () View (readFact s c modeA))
(assert (= (status chosenView) reliable))
(assert (or (= (select (facts s) c) absent)
            (not (usable (proof chosenView) (factKey c (select (facts s) c)) proved))))
(check-sat)
(pop)

(echo "P4 UNSAT - changing a relevant version reuses the old proof or discards it in history")
(push)
(assert (distinct ver2 ver))
(assert (or (not (pendingCheck afterEdit c))
            (distinct (select (ledger afterEdit) 1) pass)
            (distinct (text (readFact afterEdit c off)) edited)))
(check-sat)
(pop)

(echo "P5 UNSAT - appending validly alters an already assigned evidence record")
(push)
(assert (> priorEvidenceId 0))
(assert (< priorEvidenceId (nextId s)))
(assert (runFormal s autoReady artifact t))
(assert (distinct (select (ledger s) priorEvidenceId)
                  (select (ledger t) priorEvidenceId)))
(check-sat)
(pop)

(echo "P6 UNSAT - a proof for a different claim, scope or statement promotes a pending input")
(push)
(assert ((_ is receipt) artifact))
(assert (or (distinct (claimId (subject artifact)) c)
            (distinct (scopeId (subject artifact)) area)
            (distinct (statementId (subject artifact)) body)))
(assert (runFormal withFact autoReady artifact t))
(assert (not (pendingCheck t c)))
(check-sat)
(pop)

(echo "P7 UNSAT - an inconclusive rerun erases an applicable proof")
(push)
(assert (runFormal withProof autoReady undecided t))
(assert (or (distinct (status (readFact t c off)) reliable)
            (distinct (proof (readFact t c off)) pass)))
(check-sat)
(pop)

(echo "P8 UNSAT - an applicable counterexample is hidden, including alongside an applicable proof")
(push)
(assert (or (distinct (status (readFact (appendReceipt withFact fail) c off))
                      counterexample)
            (distinct (status (readFact (appendReceipt withProof fail) c off))
                      disputed)
            (distinct (counterEvidence (readFact (appendReceipt withProof fail) c off))
                      fail)))
(check-sat)
(pop)

(echo "P9 UNSAT - a statement edit modifies another claim")
(push)
(assert (distinct c q))
(assert (distinct (readFact (saveFact s c edited) q off)
                  (readFact s q off)))
(check-sat)
(pop)

; Negative controls intentionally replace one part of the protocol.
(define-fun badRead ((s Store) (c Int) (m Mode)) View
  (ite (= m autoReady) (readFact s c m)
       (view (select (facts s) c) pending noEvidence noEvidence)))

(echo "N1 SAT - gate reading the shared proof on the local mode")
(push)
(assert (distinct (badRead withProof c autoReady) (badRead withProof c off)))
(check-sat)
(get-value ((status (badRead withProof c autoReady)) (status (badRead withProof c off))))
(pop)

(echo "N2 SAT - carry the previous trust label forward after changing inputs")
(push)
(assert (distinct ver2 ver))
(assert (= (status (readFact withProof c off)) reliable))
(assert (distinct (status (readFact withProof c off)) (status (readFact afterEdit c off))))
(check-sat)
(get-value (ver ver2 (status (readFact withProof c off)) (status (readFact afterEdit c off))))
(pop)

(echo "N3 SAT - remove the ready-mode guard and append a proof with off selected")
(push)
(assert (= modeA off))
(assert (= t (appendReceipt withFact pass)))
(assert (= (status (readFact t c modeA)) reliable))
(check-sat)
(get-value (modeA (status (readFact t c off)) (nextId t)))
(pop)
