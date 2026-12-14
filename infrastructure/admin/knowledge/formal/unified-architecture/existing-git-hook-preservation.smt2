(set-logic QF_UF)

; Admission abstraction for an existing reviewed private guard. Local fixture
; tests verify byte preservation and the actual Git ref stream at the boundary.
(declare-const foreign-hook Bool)
(declare-const preservation-approved Bool)
(declare-const pinned-bytes-match Bool)
(declare-const existing-guard-passed Bool)
(declare-const agpk-gate-passed Bool)
(declare-const local-only-publication Bool)

(define-fun attached () Bool
  (or (not foreign-hook) (and preservation-approved pinned-bytes-match)))

(define-fun allowed () Bool
  (and attached (or (not foreign-hook) existing-guard-passed)
       agpk-gate-passed (not local-only-publication)))

(echo "H1 SAT - a reviewed guard and passing AGPK gate can allow an operation")
(push)
(assert (and foreign-hook allowed))
(check-sat)
(pop)

(echo "H2 UNSAT - a foreign guard cannot attach without approval and exact bytes")
(push)
(assert (and foreign-hook attached (not (and preservation-approved pinned-bytes-match))))
(check-sat)
(pop)

(echo "H3 UNSAT - an existing guard rejection or AGPK rejection prevents admission")
(push)
(assert (and foreign-hook allowed (not (and existing-guard-passed agpk-gate-passed))))
(check-sat)
(pop)

(echo "H4 UNSAT - a preserved guard cannot enable publication for a local product")
(push)
(assert (and allowed local-only-publication))
(check-sat)
(pop)

(echo "H5 SAT - skipping the existing guard would admit an AGPK-checked unsafe operation")
(push)
(assert (and foreign-hook attached (not existing-guard-passed) agpk-gate-passed))
(check-sat)
(pop)
