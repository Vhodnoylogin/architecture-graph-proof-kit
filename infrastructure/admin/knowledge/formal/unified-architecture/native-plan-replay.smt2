; A plan already selected at its Git baseline. Pending product bytes are an
; input to the projector, never a precondition for invoking the proof checker.
; Integers denote content identities. A changed owner decision, task, graph
; closure, product commit, or plan yields a different subject identity.
(set-logic ALL)
(declare-datatypes () ((State historical reproved projected sealed)))
(declare-const oldSubject Int)
(declare-const currentSubject Int)
(declare-const oldTree Int)
(declare-const currentTree Int)
(declare-const oldPackage Int)
(declare-const currentPackage Int)
(declare-const oldReceipt Bool)
(declare-const pinnedPackages Bool)
(declare-const positive Bool)
(declare-const negative Bool)
(declare-const hostReceipt Bool)
(declare-const currentInputs Bool)
(declare-const namedHeader Bool)
(declare-const exactDeclaration Bool)
(declare-const boundInclude Bool)
(declare-const extraTokens Bool)
(define-fun reprove () Bool
  (and (= oldSubject currentSubject) oldReceipt pinnedPackages positive negative currentInputs))
(define-fun project () Bool
  (and namedHeader exactDeclaration boundInclude (not extraTokens)))
(define-fun step ((s State) (t State)) Bool
  (or (and (= s historical) reprove (= t reproved))
      (and (= s reproved) hostReceipt currentInputs project (= t projected))
      (and (= s projected) (= oldTree currentTree) hostReceipt currentInputs (= t sealed))))
(define-fun replay () Bool
  (and (step historical reproved) (step reproved projected) (step projected sealed)))
(define-fun circular-step ((s State) (t State)) Bool
  (and (step s t) (=> (= t reproved) (= s sealed))))
(echo "R1 SAT - changed verifier and an exact staged native pair can reach a seal")
(push) (assert (and (distinct oldPackage currentPackage) replay)) (check-sat) (pop)
(echo "R2 UNSAT - the fresh positive check alone authorizes a different verifier")
(push) (assert (and (distinct oldPackage currentPackage) (not negative) replay)) (check-sat) (pop)
(echo "R3 UNSAT - a changed semantic subject or unchecked package retains a seal")
(push) (assert (and (or (distinct oldSubject currentSubject) (not pinnedPackages)) replay)) (check-sat) (pop)
(echo "R4 UNSAT - a hand-written receipt or drift after verification retains a seal")
(push) (assert (and (or (not oldReceipt) (not hostReceipt) (not currentInputs)) replay)) (check-sat) (pop)
(echo "R5 UNSAT - unmodeled declarations, a different include or an unrelated header are covered")
(push) (assert (and (or extraTokens (not namedHeader) (not exactDeclaration) (not boundInclude)) replay)) (check-sat) (pop)
(echo "R6 UNSAT - a different staged tree receives this tree's seal")
(push) (assert (and (distinct oldTree currentTree) replay)) (check-sat) (pop)
(echo "R7 SAT - making the seal a prerequisite for replay reproduces the circular wait")
(push) (assert (and replay (not (exists ((next State)) (circular-step historical next))))) (check-sat) (pop)
