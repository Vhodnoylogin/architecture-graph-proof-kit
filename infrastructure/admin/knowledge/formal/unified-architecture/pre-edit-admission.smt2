(set-logic QF_LIA)

; Model verification of an explicit AGPK operation. Ordinary client tools use advisory-workflow.smt2.
(declare-const start Int)
(declare-const proof Int)
(declare-const operation Int)
(declare-const start-current Bool)
(declare-const proof-current Bool)
(declare-const same-chat Bool)
(declare-const selected-live Bool)
(declare-const trusted-hook Bool)
(define-fun eligible () Bool
  (and trusted-hook same-chat start-current proof-current selected-live
       (> start 0) (< start proof) (< proof operation)))

(echo "E1 SAT - an exact verified plan permits a managed operation")
(push)
(assert eligible)
(check-sat)
(pop)

(echo "E2 UNSAT - start without proof cannot certify a managed operation")
(push)
(assert eligible)
(assert (= proof 0))
(check-sat)
(pop)

(echo "E3 UNSAT - a stale Git baseline or graph selection cannot certify the operation")
(push)
(assert eligible)
(assert (or (not proof-current) (not start-current) (not selected-live)))
(check-sat)
(pop)

(echo "E4 UNSAT - a new chat cannot borrow the previous chat's proof")
(push)
(assert eligible)
(assert (not same-chat))
(check-sat)
(pop)

(echo "E5 SAT - removing the chat requirement permits borrowing another proof")
(push)
(assert (and trusted-hook start-current proof-current selected-live
             (> start 0) (< start proof) (< proof operation)))
(assert (not same-chat))
(check-sat)
(pop)

(echo "E6 UNSAT - installation without delivered trusted hooks does not establish admission")
(push)
(assert eligible)
(assert (not trusted-hook))
(check-sat)
(pop)
