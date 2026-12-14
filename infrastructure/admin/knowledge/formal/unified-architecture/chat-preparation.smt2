(set-logic QF_BV)
; One fixed, enrolled task and stable epoch. The source instruction and checkout
; exist, storage/solver calls succeed, and the coordinator can supply a valid
; plan. Successful transitions add one fact. Page transfer is abstracted into
; confirmation. A technical scope can be prepared from new or existing graph
; facts. A failed or repeated call adds no fact. Revocation starts a new epoch.
(define-sort State () (_ BitVec 9))
(define-fun empty () State #b000000000)
(define-fun isolated () State #b000000001)
(define-fun started () State #b000000010)
(define-fun context () State #b000000100)
(define-fun decision () State #b000001000)
(define-fun scope () State #b000010000)
(define-fun draft () State #b000100000)
(define-fun proof () State #b001000000)
(define-fun receipt () State #b010000000)
(define-fun delegated () State #b100000000)
(define-fun all-facts () State #b111111111)
(define-fun has ((state State) (facts State)) Bool (= (bvand state facts) facts))
(define-fun prerequisites ((op State)) State
  (ite (= op isolated) empty
  (ite (= op started) isolated
  (ite (= op context) started
  (ite (= op decision) context
  (ite (= op scope) decision
  (ite (= op draft) context
  (ite (= op proof) (bvor scope draft)
  (ite (= op receipt) proof receipt)))))))))
(define-fun known ((op State)) Bool
  (and (distinct op empty) (= (bvand op (bvsub op isolated)) empty)))
(define-fun ready ((state State) (op State)) Bool
  (and (known op) (not (has state op)) (has state (prerequisites op))))
(define-fun next ((state State) (op State) (after State)) Bool
  (and (ready state op) (= after (bvor state op))))
(define-fun consistent ((s State)) Bool
  (and (=> (has s started) (has s isolated))
       (=> (has s context) (has s started))
       (=> (has s decision) (has s context))
       (=> (has s scope) (has s decision))
       (=> (has s draft) (has s context))
       (=> (has s proof) (has s (bvor scope draft)))
       (=> (has s receipt) (has s proof))
       (=> (has s delegated) (has s receipt))))
(define-fun progress ((s State)) Bool
  (or (ready s isolated) (ready s started) (ready s context)
      (ready s decision) (ready s scope) (ready s draft) (ready s proof)
      (ready s receipt) (ready s delegated)))
(declare-const s State)
(declare-const t State)
(declare-const op State)
(echo "C1 UNSAT - the initial task violates a phase prerequisite")
(push) (assert (not (consistent empty))) (check-sat) (pop)
(echo "C2 UNSAT - a successful step breaks a phase prerequisite")
(push) (assert (and (consistent s) (next s op t) (not (consistent t)))) (check-sat) (pop)
(echo "C3 UNSAT - a consistent unfinished task has no enabled new step")
(push) (assert (and (consistent s) (distinct s all-facts) (not (progress s)))) (check-sat) (pop)
(echo "C4 UNSAT - a successful step fails to strictly increase the finite rank")
(push) (assert (and (next s op t) (bvule t s))) (check-sat) (pop)
(echo "C5 SAT - the coordinator can record the task before drafting or proving the plan")
(push) (assert (and (consistent s) (ready s decision) (not (has s draft)) (not (has s proof)))) (check-sat) (pop)
(echo "C6 UNSAT - code delegation is admitted before plan delivery")
(push) (assert (and (ready s delegated) (not (has s receipt)))) (check-sat) (pop)
; An arbitrary local interleaving over the five clients. Only the selected
; client's successor can change. No progress step inspects another client.
(define-sort Chat () (_ BitVec 3))
(declare-const actor Chat)
(declare-const other Chat)
(declare-const foreign-state State)
(define-fun after-step ((observer Chat) (previous State)) State
  (ite (= observer actor) t previous))
(echo "C7 UNSAT - a successful step changes another assigned chat")
(push) (assert (and (bvult actor #b101) (bvult other #b101) (distinct other actor)
                    (next s op t) (distinct (after-step other foreign-state) foreign-state)))
(check-sat) (pop)
(echo "C8 SAT - one chat can delegate while another has not started")
(push) (assert (and (distinct actor other) (bvult actor #b101) (bvult other #b101)
                    (= foreign-state empty) (consistent s) (next s delegated t))) (check-sat) (pop)
; Mutant: registration demands the proof that consumes this very decision.
(define-fun mutant-ready ((s State) (op State)) Bool
  (and (ready s op) (=> (= op decision) (has s receipt))))
(echo "C9 SAT - adding a receipt prerequisite to decision creates a reachable deadlock")
(push) (assert (and (next empty isolated isolated)
                    (next isolated started #b000000011)
                    (next #b000000011 context #b000000111)
                    (next #b000000111 draft s)
                    (not (or (mutant-ready s isolated) (mutant-ready s started)
                             (mutant-ready s context) (mutant-ready s decision)
                             (mutant-ready s scope) (mutant-ready s draft)
                             (mutant-ready s proof) (mutant-ready s receipt)
                             (mutant-ready s delegated))))) (check-sat) (pop)
(echo "C10 SAT - a proved and delivered plan admits its local delegation")
(push) (assert (and (consistent s) (next s delegated all-facts))) (check-sat) (pop)

; A trusted client can select a second registered product. A completed switch
; selects its own stored facts. An unsuccessful preparation keeps the old
; selection. No switch advances either product's facts.
(declare-const switching Bool)
(declare-const destination-ready Bool)
(declare-const first-product State)
(declare-const second-product State)
(define-fun selected-state () State
  (ite (and switching destination-ready) second-product first-product))
(echo "C11 SAT - a chat can start a new product while its first plan is pending")
(push) (assert (and switching destination-ready (= first-product #b000101111)
                    (= second-product isolated) (ready selected-state started))) (check-sat) (pop)
(echo "C12 UNSAT - switching can reuse the first product receipt on the second")
(push) (assert (and switching destination-ready (has first-product receipt)
                    (not (has second-product receipt)) (ready selected-state delegated))) (check-sat) (pop)
(echo "C13 UNSAT - an incomplete switch displaces the current product state")
(push) (assert (and switching (not destination-ready) (distinct selected-state first-product))) (check-sat) (pop)

; A private workspace can be prepared through the saved W2 product policy.
; W4 proof authority and foreign product policies are not produced by selection.
(declare-const enrolled Bool)
(declare-const saved-w2 Bool)
(declare-const primary-w4-enabled Bool)
(define-fun can-select () Bool (and enrolled (or saved-w2 primary-w4-enabled)))
(echo "C14 UNSAT - enrolled W2 preparation requires an additional W4 installation flag")
(push) (assert (and enrolled saved-w2 (not primary-w4-enabled) (not can-select))) (check-sat) (pop)
(echo "C15 UNSAT - a product outside the enrolled checkout can obtain a workspace")
(push) (assert (and (not enrolled) can-select)) (check-sat) (pop)
(echo "C16 SAT - W2 preparation is reachable while W4 proof authority remains off")
(push) (assert (and can-select saved-w2 (not primary-w4-enabled) (next empty isolated isolated))) (check-sat) (pop)

; At a stable product revision each registered W2 operation consumes its own
; workspace facts. A same-task continuation may arrive before receipt delivery.
(define-sort W2 () (_ BitVec 4))
(define-fun w2-step ((s W2) (i W2)) Bool
  (or (and (= i #x1) (= s #x0))       ; delivered technical proof
      (and (= i #x2) (= s #x1))       ; execute its registered test
      (and (= i #x4) (= s #x3))       ; review the acceptance procedure
      (and (= i #x8) (= s #x7))))     ; run acceptance with that review
(declare-const w W2)
(define-fun valid-w2 ((s W2)) Bool (or (= s #x0) (= s #x1) (= s #x3) (= s #x7) (= s #xf)))
(echo "C17 UNSAT - an unfinished W2 product with its valid inputs is stuck")
(push) (assert (and (valid-w2 w) (distinct w #xf)
                    (not (or (w2-step w #x1) (w2-step w #x2) (w2-step w #x4) (w2-step w #x8)))))
(check-sat) (pop)
(echo "C18 UNSAT - a procedure can run before the review of its passing test")
(push) (assert (and (w2-step w #x8) (distinct (bvand w #x6) #x6))) (check-sat) (pop)
(declare-const baseline-current Bool)
(declare-const same-instruction Bool)
(declare-const start-confirmed Bool)
(declare-const proof-applicable Bool)
(declare-const receipt-exists Bool)
(define-fun may-reassess () Bool (and same-instruction baseline-current
                                       (ite receipt-exists proof-applicable start-confirmed)))
(echo "C19 SAT - a continuation can refresh a task before its first proof exists")
(push) (assert (and may-reassess (not receipt-exists) (not proof-applicable))) (check-sat) (pop)
(echo "C20 UNSAT - reassessment silently transfers a prior receipt to a changed task")
(push) (assert (and may-reassess receipt-exists (not same-instruction))) (check-sat) (pop)
