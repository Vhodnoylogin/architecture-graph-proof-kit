(set-logic QF_UF)
; Abstract the checks for a read-only request, not OS-level filesystem isolation.
(declare-const registered Bool)
(declare-const identity-matches Bool)
(declare-const path-contained Bool)
(declare-const operation-read-only Bool)
(define-fun admitted () Bool
  (and registered identity-matches path-contained operation-read-only))

(echo "A1 SAT - a registered exact read is reachable")
(push)
(assert admitted)
(check-sat)
(pop)

(echo "A2 UNSAT - no request missing a required check is admitted")
(push)
(assert admitted)
(assert (or (not registered) (not identity-matches) (not path-contained) (not operation-read-only)))
(check-sat)
(pop)

(echo "A3 SAT - a weakened policy can admit a foreign identity")
(push)
(assert (and registered path-contained operation-read-only))
(assert (not identity-matches))
(check-sat)
(pop)
