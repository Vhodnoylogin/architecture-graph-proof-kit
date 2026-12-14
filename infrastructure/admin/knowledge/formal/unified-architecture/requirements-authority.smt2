(set-logic QF_UF)

; Preconditions at the proof admission boundary, before invoking Lean or Z3.
(declare-const git-mode Bool)
(declare-const approved-ancestor Bool)
(declare-const saved-match Bool)
(declare-const index-match Bool)
(declare-const working-match Bool)
(declare-const signature-valid Bool)
(define-fun admitted () Bool
  (ite git-mode
       (and approved-ancestor saved-match index-match working-match)
       signature-valid))

(echo "G1 SAT - matching pinned inputs can pass without a signer")
(push)
(assert (and git-mode admitted (not signature-valid)))
(check-sat)
(pop)

(echo "G2 UNSAT - working index or committed drift cannot pass")
(push)
(assert (and git-mode admitted (not (and saved-match index-match working-match))))
(check-sat)
(pop)

(echo "G3 UNSAT - a pin outside approved history cannot pass")
(push)
(assert (and git-mode admitted (not approved-ancestor)))
(check-sat)
(pop)

(echo "G4 UNSAT - signed mode cannot fall back to matching Git inputs")
(push)
(assert (and (not git-mode) admitted (not signature-valid)))
(check-sat)
(pop)

(echo "G5 SAT - ignoring the pinned saved bytes admits a committed edit")
(push)
(assert (and git-mode approved-ancestor index-match working-match (not saved-match)))
(check-sat)
(pop)
