(set-logic QF_UF)

; Abstract admission contract. Git path handling, objects and hook wiring are
; exercised by the local integration tests rather than interpreted by this model.
(declare-const local-id Bool)
(declare-const owner-binding Bool)
(declare-const configured-origin-matches Bool)
(declare-const effective-fetch-matches Bool)
(declare-const effective-push-matches Bool)
(declare-const bare-anchor-exists Bool)
(declare-const source-descends-from-anchor Bool)
(declare-const remote-publication-approved Bool)
(declare-const accepted-plan Bool)

(define-fun local-admitted () Bool
  (and local-id owner-binding configured-origin-matches
       effective-fetch-matches effective-push-matches
       bare-anchor-exists source-descends-from-anchor))

(define-fun publication-admitted () Bool
  (and (not local-id) remote-publication-approved))

(define-fun local-edit-admitted () Bool
  (and local-admitted accepted-plan))

(echo "L1 SAT - a local product with exact origin and ancestry can be enrolled")
(push)
(assert local-admitted)
(check-sat)
(pop)

(echo "L2 UNSAT - a rewritten effective destination cannot qualify")
(push)
(assert (and local-admitted (not (and effective-fetch-matches effective-push-matches))))
(check-sat)
(pop)

(echo "L3 UNSAT - a missing owner binding or unrelated source cannot qualify")
(push)
(assert (and local-admitted (not (and owner-binding bare-anchor-exists source-descends-from-anchor))))
(check-sat)
(pop)

(echo "L4 UNSAT - even an enrolled local product cannot publish")
(push)
(assert (and local-admitted publication-admitted))
(check-sat)
(pop)

(echo "L5 SAT - checking fetch alone admits a divergent push destination")
(push)
(assert (and local-id owner-binding configured-origin-matches effective-fetch-matches
             bare-anchor-exists source-descends-from-anchor (not effective-push-matches)))
(check-sat)
(pop)

(echo "L6 UNSAT - a valid local identity alone cannot admit a source edit")
(push)
(assert (and local-edit-admitted (not accepted-plan)))
(check-sat)
(pop)
