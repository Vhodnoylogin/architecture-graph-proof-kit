(set-logic QF_UF)

(declare-const codex Bool)
(declare-const tool-event Bool)
(declare-const command-tool Bool)
(declare-const agpk-prefix Bool)
(declare-const ordinary-allowed-by-client Bool)
(declare-const plan-verified Bool)
(declare-const worker-scope-matches Bool)
(declare-const evidence-matches Bool)
(declare-const native-git-valid Bool)
(declare-const prior-hook-allows Bool)
(declare-const committed-tree-matches Bool)

(define-fun agpk-request () Bool (and tool-event command-tool agpk-prefix))
(define-fun codex-ordinary-execution () Bool
  (and codex tool-event (not agpk-request) ordinary-allowed-by-client))
(define-fun managed-worker-execution () Bool
  (and agpk-request plan-verified worker-scope-matches))
(define-fun managed-acceptance () Bool
  (and managed-worker-execution evidence-matches))
(define-fun local-commit () Bool
  (and native-git-valid prior-hook-allows))
(define-fun checked-implementation () Bool
  (and local-commit managed-acceptance committed-tree-matches))

(echo "C1 SAT - a Codex process check can run before plan verification")
(push)
(assert (and codex tool-event command-tool (not agpk-prefix)
             ordinary-allowed-by-client (not plan-verified) codex-ordinary-execution))
(check-sat)
(pop)

(echo "C2 UNSAT - Codex ordinary commands cannot reach AGPK admission")
(push)
(assert (and codex-ordinary-execution agpk-request))
(check-sat)
(pop)

(echo "C3 UNSAT - an AGPK worker cannot run with no verified plan")
(push)
(assert (and managed-worker-execution (not plan-verified)))
(check-sat)
(pop)

(echo "C4 UNSAT - an AGPK worker cannot borrow another checkout")
(push)
(assert (and managed-worker-execution (not worker-scope-matches)))
(check-sat)
(pop)

(echo "C5 UNSAT - an AGPK worker cannot record mismatched acceptance evidence")
(push)
(assert (and managed-acceptance (not evidence-matches)))
(check-sat)
(pop)

(echo "C6 SAT - a scoped operation with the verified plan and evidence can finish")
(push)
(assert managed-acceptance)
(check-sat)
(pop)

(echo "C7 SAT - a local Git checkpoint can succeed with no verified plan")
(push)
(assert (and local-commit (not plan-verified)))
(check-sat)
(pop)

(echo "C8 UNSAT - AGPK can accept a local checkpoint without a verified plan")
(push)
(assert (and checked-implementation (not plan-verified)))
(check-sat)
(pop)

(echo "C9 UNSAT - a local checkpoint can skip the prior repository hook")
(push)
(assert (and local-commit (not prior-hook-allows)))
(check-sat)
(pop)

(echo "C10 UNSAT - an implementation check can certify a different committed tree")
(push)
(assert (and checked-implementation (not committed-tree-matches)))
(check-sat)
(pop)
(echo "C11 SAT - Git and the verified implementation can both succeed")
(push)
(assert checked-implementation)
(check-sat)
(pop)

; Windows creation flags are evaluated at each launch, independently of the parent.
(declare-const host-without-console Bool)
(declare-const background-tool Bool)
(declare-const child-no-window Bool)
(declare-const parent-no-window Bool)
(define-fun creates-console-window () Bool
  (and host-without-console (not child-no-window)))
(define-fun compliant-background-launch () Bool
  (and background-tool child-no-window))

(echo "C12 UNSAT - a compliant Windows background launch opens a console window")
(push)
(assert (and host-without-console compliant-background-launch creates-console-window))
(check-sat)
(pop)

(echo "C13 SAT - hiding only the worker can leave its child console visible")
(push)
(assert (and host-without-console background-tool parent-no-window
             (not child-no-window) creates-console-window))
(check-sat)
(pop)

(echo "C14 SAT - a background task can launch and remain console-free")
(push)
(assert (and host-without-console parent-no-window compliant-background-launch
             (not creates-console-window)))
(check-sat)
(pop)

(declare-const session-start Bool)
(declare-const pending-draft Bool)
(declare-const owner-paused Bool)
(declare-const checkout-unavailable Bool)
(declare-const status-request Bool)
(define-fun startup-recovery-message () Bool
  (and session-start (or owner-paused checkout-unavailable)))
(define-fun reports-pending-draft () Bool
  (and status-request pending-draft (not checkout-unavailable)))

(echo "C15 UNSAT - a routine pending draft triggers a startup recovery message")
(push)
(assert (and session-start pending-draft (not owner-paused)
             (not checkout-unavailable) startup-recovery-message))
(check-sat)
(pop)

(echo "C16 SAT - counting pending drafts as a reason for a startup notice repeats the message")
(push)
(assert (and session-start pending-draft (not owner-paused) (not checkout-unavailable)
             (and session-start (or owner-paused checkout-unavailable pending-draft))))
(check-sat)
(pop)

(echo "C17 SAT - an explicit status request reports the pending draft with quiet startup")
(push)
(assert (and session-start status-request pending-draft
             (not startup-recovery-message) reports-pending-draft))
(check-sat)
(pop)

(echo "C18 UNSAT - a paused session or an unavailable checkout is silently ignored at startup")
(push)
(assert (and session-start (or owner-paused checkout-unavailable) (not startup-recovery-message)))
(check-sat)
(pop)

(declare-const hidden-worker-console Bool)
(declare-const descendant-requests-new-console Bool)
(define-fun legacy-child-visible () Bool
  (and background-tool (not child-no-window)
       (or (not hidden-worker-console) descendant-requests-new-console)))

(echo "C19 UNSAT - an ordinary child of a hidden worker creates a visible console")
(push)
(assert (and background-tool hidden-worker-console
             (not descendant-requests-new-console) legacy-child-visible))
(check-sat)
(pop)

(echo "C20 SAT - an unflagged child of a detached monitor can create a visible console")
(push)
(assert (and background-tool (not hidden-worker-console) (not child-no-window)
             (not descendant-requests-new-console) legacy-child-visible))
(check-sat)
(pop)

(echo "C21 SAT - a legacy background child can complete with inherited hidden console")
(push)
(assert (and background-tool hidden-worker-console (not child-no-window)
             (not descendant-requests-new-console) (not legacy-child-visible)))
(check-sat)
(pop)
