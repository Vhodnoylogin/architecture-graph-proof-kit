; Existence and counterexamples for the read-only graphic grouping rule.
(set-logic QF_LIA)
(declare-const eligible Bool)
(declare-const reviewed Bool)
(declare-const protected Bool)
(declare-const exact-snapshot Bool)
(define-fun folded () Bool (and eligible reviewed (not protected) exact-snapshot))
(echo "P1 SAT - reviewed eligible item may be grouped at its snapshot")
(push) (assert folded) (check-sat) (pop)
(echo "P2 UNSAT - protected item cannot be grouped")
(push) (assert (and folded protected)) (check-sat) (pop)
(echo "P3 UNSAT - changed revision requires a new review")
(push) (assert (and folded (not exact-snapshot))) (check-sat) (pop)
; Node 1 receives from node 0; a different member 2 points to node 3.
(define-fun link ((a Int) (b Int)) Bool
  (or (and (= a 0) (= b 1)) (and (= a 2) (= b 3))))
(define-fun group ((x Int)) Bool (or (= x 1) (= x 2)))
(declare-const ingress Int)
(declare-const egress Int)
(define-fun two-bundles () Bool
  (and (group ingress) (link 0 ingress) (group egress) (link egress 3)))
(echo "P4 SAT - a display group may have distinct ingress and egress ports")
(push) (assert (and two-bundles (distinct ingress egress))) (check-sat) (pop)
(echo "P5 UNSAT - the two display bundles do not supply a real middle node")
(push) (assert (and two-bundles (= ingress egress))) (check-sat) (pop)
; Admission to the higher-level group for two implemented details. Independent
; source positions are fixed in the review; neither the raw product declaration
; nor a positive test alone establishes recorded product acceptance.
(declare-const native-change Bool)
(declare-const exact-product-pin Bool)
(declare-const exact-hashes Bool)
(declare-const passed-test Bool)
(declare-const acceptance-after-test Bool)
(declare-const exact-review Bool)
(declare-const external-use Bool)
(declare-const primary-model Bool)
(declare-const workflow-four Bool)
(declare-const primary-envelope-matches Bool)
(declare-const raw-experiment Bool)
(define-fun valid-completion-provenance () Bool
  (and (not raw-experiment)
       (=> primary-model (and workflow-four primary-envelope-matches))))
(define-fun accepted () Bool
  (and native-change exact-product-pin exact-hashes passed-test acceptance-after-test
       valid-completion-provenance))
(define-fun grouped-stage () Bool
  (and accepted exact-review (not external-use)))
(echo "P6 SAT - two internal details can be grouped after acceptance at their source pins")
(push) (assert grouped-stage) (check-sat) (pop)
(echo "P7 UNSAT - a stale source or a missing acceptance receipt closes the stage")
(push) (assert (and grouped-stage (or (not exact-product-pin) (not exact-hashes) (not acceptance-after-test))))
(check-sat) (pop)
(echo "P8 UNSAT - an observed consumer pin enters a completed display group")
(push) (assert (and grouped-stage external-use)) (check-sat) (pop)
(echo "P9 SAT - a normalized primary-model W4 receipt can contribute to a group")
(push) (assert (and grouped-stage primary-model workflow-four primary-envelope-matches))
(check-sat) (pop)
(echo "P10 UNSAT - raw experiment or incompatible primary provenance cannot group a change")
(push)
(assert (and grouped-stage
             (or raw-experiment
                 (and primary-model (or (not workflow-four) (not primary-envelope-matches))))))
(check-sat) (pop)
