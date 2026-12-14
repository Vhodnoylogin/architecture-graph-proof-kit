(set-logic QF_LIA)

; Times denote ordered observations in one turn. Receipt inputs summarize
; implementation checks; a chat's own account of its work is not a receipt.
(declare-const monitor-available Bool)
(declare-const client-permits Bool)
(declare-const scoped-plan Bool)
(declare-const exact-acceptance-evidence Bool)
(declare-const work-observed Bool)
(declare-const context-complete Bool)
(declare-const graph-rows-observed Bool)
(declare-const same-context-scope Bool)
(declare-const same-result-scope Bool)
(declare-const generation-pinned Bool)
(declare-const context-at Int)
(declare-const first-work-at Int)
(declare-const last-work-at Int)
(declare-const result-at Int)
(declare-const prompt-hook-returns-context Bool)
(declare-const verified-product-binding Bool)
(declare-const readable-published-view Bool)

(assert (<= first-work-at last-work-at))

(define-fun ordinary-tool ((audit Bool) (plan Bool)) Bool client-permits)
(define-fun turn-can-end ((audit Bool) (context Bool) (result Bool)) Bool true)
(define-fun timely-context () Bool
  (and context-complete same-context-scope generation-pinned (< context-at first-work-at)))
(define-fun recorded-result () Bool
  (and graph-rows-observed same-result-scope (< last-work-at result-at)))
(define-fun context-not-observed () Bool
  (and monitor-available work-observed (not timely-context)))
(define-fun result-not-observed () Bool
  (and monitor-available work-observed (not recorded-result)))
(define-fun checked-acceptance () Bool (and scoped-plan exact-acceptance-evidence))
(define-fun automatic-context () Bool
  (and prompt-hook-returns-context verified-product-binding readable-published-view same-context-scope generation-pinned))

(echo "G1 SAT - a turn reads pinned context, works and records graph rows before formal acceptance")
(push)
(assert (and monitor-available work-observed timely-context recorded-result client-permits
             (ordinary-tool monitor-available scoped-plan) (not scoped-plan) (not checked-acceptance)
             (not context-not-observed) (not result-not-observed)
             (turn-can-end monitor-available timely-context recorded-result)))
(check-sat)
(pop)

(echo "G11 SAT - bound published context can be supplied before work during a monitor outage")
(push)
(assert (and automatic-context (not monitor-available) (< context-at first-work-at)
             client-permits (ordinary-tool monitor-available scoped-plan)))
(check-sat)
(pop)

(echo "G12 UNSAT - missing publication or unverified product binding supplies automatic context")
(push)
(assert (and automatic-context (or (not readable-published-view) (not verified-product-binding))))
(check-sat)
(pop)

(echo "G13 SAT - graph unavailable and no context leaves ordinary work and Stop reachable")
(push)
(assert (and (not readable-published-view) (not automatic-context) client-permits
             (ordinary-tool monitor-available scoped-plan)
             (turn-can-end monitor-available false false)))
(check-sat)
(pop)

(echo "G2 UNSAT - incomplete, unpinned, foreign or late context is timely context")
(push)
(assert (and timely-context (or (not context-complete) (not same-context-scope)
                                (not generation-pinned) (>= context-at first-work-at))))
(check-sat)
(pop)

(echo "G3 SAT - work before the context read produces an advisory finding")
(push)
(assert (and monitor-available work-observed context-complete same-context-scope generation-pinned
             (> context-at first-work-at) context-not-observed client-permits
             (ordinary-tool monitor-available scoped-plan)))
(check-sat)
(pop)

(echo "G4 UNSAT - absent, foreign or early graph rows satisfy the current turn result")
(push)
(assert (and recorded-result (or (not graph-rows-observed) (not same-result-scope)
                                (<= result-at last-work-at))))
(check-sat)
(pop)

(echo "G5 SAT - observed work with no graph rows can finish with result unobserved")
(push)
(assert (and monitor-available work-observed (not graph-rows-observed) result-not-observed
             (turn-can-end monitor-available timely-context recorded-result)))
(check-sat)
(pop)

(echo "G6 UNSAT - graph observations establish formal acceptance without exact evidence")
(push)
(assert (and recorded-result checked-acceptance (or (not scoped-plan) (not exact-acceptance-evidence))))
(check-sat)
(pop)

(echo "G7 SAT - unavailable telemetry and no plan do not prevent ordinary work or Stop")
(push)
(assert (and client-permits (not monitor-available) (not scoped-plan) (not context-complete)
             (not graph-rows-observed) (ordinary-tool monitor-available scoped-plan)
             (turn-can-end monitor-available timely-context recorded-result)))
(check-sat)
(pop)

(echo "G8 UNSAT - graph observations change the client's ordinary tool decision")
(push)
(assert (or (distinct (ordinary-tool false false) (ordinary-tool true true))
            (distinct (ordinary-tool monitor-available scoped-plan) client-permits)))
(check-sat)
(pop)

(echo "G9 UNSAT - no observed work yields a missing-context or missing-result finding")
(push)
(assert (and (not work-observed) (or context-not-observed result-not-observed)))
(check-sat)
(pop)

(echo "G10 SAT - new work after the report leaves the final result unobserved")
(push)
(assert (and monitor-available work-observed graph-rows-observed same-result-scope
             (< first-work-at result-at) (< result-at last-work-at) result-not-observed))
(check-sat)
(pop)

; A matching persisted row can predate this turn. Persistence and insertion are distinct observations.
(declare-const inserted-this-turn Bool)
(declare-const readback-saved Bool)
(define-fun attributed-save () Bool (and recorded-result inserted-this-turn readback-saved))
(echo "G14 SAT - earlier insertion and matching saved readback in this turn")
(push)
(assert attributed-save)
(check-sat)
(pop)
(echo "G15 UNSAT - attributing an existing saved result to a turn with no observed write")
(push)
(assert (and recorded-result readback-saved (not inserted-this-turn) attributed-save))
(check-sat)
(pop)

; Selection is scoped before ranking. Historical fragments may identify a task
; but only a native specifies edge in the selected generation supplies a requirement.
(declare-const owns-feature Bool)
(declare-const retired Bool)
(declare-const folded Bool)
(declare-const exact-id Bool)
(declare-const current-link Bool)
(declare-const historical-link Bool)
(declare-const word-matches Int)
(declare-const competing-matches Int)
(declare-const feature-position Int)
(declare-const requirement-position Int)
(define-fun relevant ((exact Bool) (matches Int) (other-exact Bool) (other-matches Int)) Bool
  (or (and exact (not other-exact)) (and (= exact other-exact) (> matches other-matches))))
(define-fun shown-feature () Bool
  (and automatic-context owns-feature (not retired) (or (not folded) exact-id)
       (<= 0 feature-position) (< feature-position 8)))
(define-fun shown-requirement () Bool
  (and shown-feature current-link (<= 0 requirement-position) (< requirement-position 8)))
(echo "G16 SAT - an exact task can recover its folded feature and current requirement")
(push)
(assert (and shown-requirement folded exact-id (not monitor-available) (not scoped-plan)))
(check-sat)
(pop)
(echo "G17 UNSAT - word overlap outweighs an exact identifier")
(push)
(assert (relevant false word-matches true competing-matches))
(check-sat)
(pop)
(echo "G18 UNSAT - history alone, a retired feature or a foreign owner can supply a requirement")
(push)
(assert (and shown-requirement (or (and historical-link (not current-link)) retired (not owns-feature))))
(check-sat)
(pop)
(echo "G19 UNSAT - folded details without a named match or a ninth entry appear in context")
(push)
(assert (or (and shown-feature (or (and folded (not exact-id)) (>= feature-position 8)))
            (and shown-requirement (>= requirement-position 8))))
(check-sat)
(pop)
