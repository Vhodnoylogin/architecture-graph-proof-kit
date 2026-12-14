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
(declare-const destination-matches Bool)
(declare-const explicit-sync Bool)
(declare-const network-available Bool)
(declare-const git-confirmed Bool)
(declare-const dolt-confirmed Bool)
(declare-const locally-durable Bool)

(define-fun local-admitted () Bool
  (and local-id owner-binding configured-origin-matches
       effective-fetch-matches effective-push-matches
       bare-anchor-exists source-descends-from-anchor))

(define-fun publication-admitted () Bool
  (and (or (not local-id) local-admitted) remote-publication-approved destination-matches))
(define-fun pair-confirmed () Bool
  (and explicit-sync network-available destination-matches git-confirmed dolt-confirmed))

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

(echo "L4 SAT - locally identified source can be saved to the selected remote")
(push)
(assert (and local-admitted publication-admitted))
(check-sat)
(pop)
(echo "L5 UNSAT - the destination changed before the operation")
(push)
(assert (and publication-admitted (not destination-matches)))
(check-sat)
(pop)
(echo "L6 SAT - local checkpoint during an outage with remote work left pending")
(push)
(assert (and explicit-sync locally-durable (not network-available) (not pair-confirmed)))
(check-sat)
(pop)
(echo "L7 UNSAT - only Git or only Dolt suffices for confirmed journal recovery")
(push)
(assert (and pair-confirmed (or (not git-confirmed) (not dolt-confirmed))))
(check-sat)
(pop)
(echo "L8 SAT - matching journal destination and both remote checkpoints")
(push)
(assert (and locally-durable pair-confirmed))
(check-sat)
(pop)
