(set-logic ALL)
(set-option :produce-models true)
(set-option :timeout 15000)

; A missing row is distinct from an integer value, including zero.
(declare-datatype Cell ((missing) (present (value Int))))
(declare-datatype RowResult
  ((merged (combined Cell))
   (row-conflict (common-row Cell) (left-row Cell) (right-row Cell))))

(define-fun merge-row ((base Cell) (left Cell) (right Cell)) RowResult
  (ite (= left base) (merged right)
    (ite (or (= right base) (= left right)) (merged left)
      (row-conflict base left right))))

; Decisions have their own transition semantics across distinct event rows.
; Each change cites the exact decision version and includes the event identity.
(declare-datatype Status ((proposed) (approved) (rejected) (archived)))
(declare-datatype Decision ((decision (status Status) (decision-version Int))))
(declare-datatype Event
  ((no-event)
   (change (event-id Int) (event-base Decision) (target Status))))
(declare-datatype DecisionResult
  ((no-change (unchanged-decision Decision))
   (accepted (applied-event Event) (new-decision Decision))
   (decision-conflict
     (common-decision Decision) (left-event Event) (right-event Event))))

(define-fun legal-transition ((source Status) (destination Status)) Bool
  (or (and (= source proposed) (or (= destination approved) (= destination rejected)))
      (and (or (= source approved) (= source rejected)) (= destination archived))))

(define-fun applicable ((base Decision) (event Event)) Bool
  (and ((_ is change) event)
       (= (event-base event) base)
       (legal-transition (status base) (target event))))

(define-fun merge-decision ((base Decision) (left Event) (right Event)) DecisionResult
  (let ((candidate (ite (= left no-event) right left)))
    (ite (and (= left no-event) (= right no-event)) (no-change base)
      (ite (and (or (= left no-event) (= right no-event) (= left right))
                (applicable base candidate))
        (accepted candidate (decision (target candidate) (+ (decision-version base) 1)))
        (decision-conflict base left right)))))

(declare-datatype Merge
  ((merge (row-one RowResult) (row-two RowResult) (decision-result DecisionResult))))

(define-fun publishable ((result Merge)) Bool
  (and ((_ is merged) (row-one result))
       ((_ is merged) (row-two result))
       (not ((_ is decision-conflict) (decision-result result)))))

; The version identifiers denote immutable snapshots. Remote acceptance stores
; the exact request. A matching receipt is a no-op, even after later edits.
(declare-datatype Request
  ((request (expected-head Int) (new-head Int) (request-merge Merge))))
(declare-datatype Remote
  ((remote (head Int) (receipts (Array Request Bool)))))
(declare-datatype Draft ((draft (draft-one Cell) (draft-two Cell) (draft-event Event))))
(declare-datatype Machine
  ((machine (workspace Draft) (observed-remote Remote))))

(define-fun save-offline ((before Machine) (changes Draft)) Machine
  (machine changes (observed-remote before)))

(define-fun submit ((before Remote) (attempt Request)) Remote
  (ite (and (not (select (receipts before) attempt))
            (= (head before) (expected-head attempt))
            (not (= (new-head attempt) (expected-head attempt)))
            (publishable (request-merge attempt)))
    (remote (new-head attempt) (store (receipts before) attempt true))
    before))

(declare-const b1 Cell)
(declare-const b2 Cell)
(declare-const l1 Cell)
(declare-const l2 Cell)
(declare-const r1 Cell)
(declare-const r2 Cell)
(declare-const base-decision Decision)
(declare-const l-event Event)
(declare-const r-event Event)
(declare-const original Remote)
(declare-const first Request)
(declare-const peer Request)
(declare-const before-save Machine)
(declare-const unsaved Draft)

(define-fun matching-merge () Merge
  (merge (merge-row b1 l1 r1) (merge-row b2 l2 r2)
         (merge-decision base-decision l-event r-event)))
(define-fun disjoint () Bool
  (and (not (= l1 b1)) (= r1 b1) (= l2 b2) (not (= r2 b2))))
(define-fun distinct-row-edits () Bool
  (and (distinct b1 l1 r1)))
(define-fun first-attempt-valid () Bool
  (and (not (select (receipts original) first))
       (= (head original) (expected-head first))
       (not (= (expected-head first) (new-head first)))
       (publishable (request-merge first))))
(define-fun after-first () Remote (submit original first))
(define-fun after-peer () Remote (submit after-first peer))

(echo "P01 disjoint row edits and deletion are preserved [unsat]")
(push)
(assert disjoint)
(assert (= l-event no-event))
(assert (= r-event no-event))
(assert (not (and (= (row-one matching-merge) (merged l1)) (= (row-two matching-merge) (merged r2)) (publishable matching-merge))))
(check-sat)
(pop)

(echo "W01 reachable disjoint delete and insertion [sat]")
(push)
(assert (= b1 (present 12)))
(assert (= l1 missing))
(assert (= r1 b1))
(assert (= b2 missing))
(assert (= l2 b2))
(assert (= r2 (present 29)))
(assert (= l-event no-event))
(assert (= r-event no-event))
(assert (publishable matching-merge))
(check-sat)
(get-value ((row-one matching-merge) (row-two matching-merge)))
(pop)

(echo "P02 disagreement retains both row values and blocks send [unsat]")
(push)
(assert distinct-row-edits)
(assert (= (request-merge first) matching-merge))
(assert (not (and (= (row-one matching-merge) (row-conflict b1 l1 r1)) (= (submit original first) original))))
(check-sat)
(pop)

(echo "P03 separate event rows on the same decision can conflict [unsat]")
(push)
(assert (applicable base-decision l-event))
(assert (applicable base-decision r-event))
(assert (not (= l-event r-event)))
(assert (= (request-merge first) matching-merge))
(assert (not (and (= (decision-result matching-merge) (decision-conflict base-decision l-event r-event)) (= (submit original first) original))))
(check-sat)
(pop)

(echo "W02 two individually legal proposals can conflict [sat]")
(push)
(assert (= base-decision (decision proposed 7)))
(assert (= l-event (change 1 base-decision approved)))
(assert (= r-event (change 2 base-decision rejected)))
(assert (applicable base-decision l-event))
(assert (applicable base-decision r-event))
(assert (not (publishable matching-merge)))
(check-sat)
(get-value ((decision-result matching-merge)))
(pop)

(echo "P04 exact replay of a decision event reduces to one transition [unsat]")
(push)
(assert (= l-event r-event))
(assert (applicable base-decision l-event))
(assert (not (= (merge-decision base-decision l-event r-event) (accepted l-event (decision (target l-event) (+ (decision-version base-decision) 1))))))
(check-sat)
(pop)

(echo "P05 offline local save preserves draft and remote [unsat]")
(push)
(assert (not (and (= (workspace (save-offline before-save unsaved)) unsaved) (= (observed-remote (save-offline before-save unsaved)) (observed-remote before-save)))))
(check-sat)
(pop)

(echo "P06 exact request can be repeated without side effects [unsat]")
(push)
(assert (not (= (submit (submit original first) first) (submit original first))))
(check-sat)
(pop)

(echo "P07 retry with lost response preserves an intervening head [unsat]")
(push)
(assert first-attempt-valid)
(assert (not (= (head after-peer) (head after-first))))
(assert (not (and (select (receipts after-peer) first) (= (submit after-peer first) after-peer))))
(check-sat)
(pop)

(echo "W03 a lost reply plus an intervening write is reachable [sat]")
(push)
(assert first-attempt-valid)
(assert (= (head original) 0))
(assert (= (new-head first) 1))
(assert (= (new-head peer) 2))
(assert (= (head after-peer) 2))
(check-sat)
(get-value ((head original) (head after-first) (head after-peer) (head (submit after-peer first))))
(pop)

(echo "M01 last writer wins loses one valid conflicting row [sat]")
(push)
(assert distinct-row-edits)
(assert (= b1 (present 12)))
(assert (= l1 missing))
(assert (= r1 (present 13)))
(assert (not (= (merged r1) (row-conflict b1 l1 r1))))
(check-sat)
(get-value (b1 l1 r1))
(pop)

(echo "M02 appending distinct event rows can invalidate their ordering [sat]")
(push)
(assert (= base-decision (decision proposed 7)))
(assert (= l-event (change 1 base-decision approved)))
(assert (= r-event (change 2 base-decision rejected)))
(assert (applicable base-decision l-event))
(assert (applicable base-decision r-event))
(define-fun mutable-after-left () Decision (decision (target l-event) (+ (decision-version base-decision) 1)))
(assert (not (applicable mutable-after-left r-event)))
(check-sat)
(get-value (base-decision l-event r-event mutable-after-left))
(pop)

(echo "M03 blindly retrying the old write rolls back the later revision [sat]")
(push)
(assert first-attempt-valid)
(assert (= (head original) 0))
(assert (= (new-head first) 1))
(assert (= (new-head peer) 2))
(assert (= (head after-peer) 2))
(define-fun blind-retry () Remote (remote (new-head first) (receipts after-peer)))
(assert (not (= (head blind-retry) (head after-peer))))
(check-sat)
(get-value ((head after-first) (head after-peer) (head blind-retry)))
(pop)


; A separate domain validator deals with two decision replacements. The
; targets are decision identifiers 1 and 2. Missing means no replacement.
(define-fun valid-replacements ((one Cell) (two Cell)) Bool
  (and (or (= one missing) (= one (present 2)))
       (or (= two missing) (= two (present 1)))
       (not (and (= one (present 2)) (= two (present 1))))))

(define-fun approved-replacements ((proposal Merge)) Bool
  (and (publishable proposal)
       (valid-replacements (combined (row-one proposal)) (combined (row-two proposal)))))

(echo "P08 combined replacement-cycle validation rejects an individually valid union [unsat]")
(push)
(assert (= b1 missing))
(assert (= b2 missing))
(assert disjoint)
(assert (= l-event no-event))
(assert (= r-event no-event))
(assert (valid-replacements l1 l2))
(assert (valid-replacements r1 r2))
(assert (approved-replacements matching-merge))
(check-sat)
(pop)

(echo "W04 a compatible decision replacement is accepted [sat]")
(push)
(assert (= b1 missing))
(assert (= b2 missing))
(assert (= l1 (present 2)))
(assert (= l2 missing))
(assert (= r1 missing))
(assert (= r2 missing))
(assert (= l-event no-event))
(assert (= r-event no-event))
(assert (approved-replacements matching-merge))
(check-sat)
(get-value ((row-one matching-merge) (row-two matching-merge)))
(pop)

(echo "M04 per-machine validation alone can accept a cycle [sat]")
(push)
(assert (= b1 missing))
(assert (= b2 missing))
(assert disjoint)
(assert (= l-event no-event))
(assert (= r-event no-event))
(assert (valid-replacements l1 l2))
(assert (valid-replacements r1 r2))
(assert (publishable matching-merge))
(assert (not (valid-replacements (combined (row-one matching-merge)) (combined (row-two matching-merge)))))
(check-sat)
(get-value ((row-one matching-merge) (row-two matching-merge)))
(pop)
