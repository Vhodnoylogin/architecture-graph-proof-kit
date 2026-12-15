-- Standalone finite model. The host supplies genuine principal identities.
def distinctRoles (lead writer critic : Nat) : Prop :=
  lead ≠ writer ∧ writer ≠ critic ∧ lead ≠ critic
def validRoot (same reason linked : Prop) := same ∨ (reason ∧ linked)
theorem revision (r l : Prop) (ok : validRoot False r l) : r ∧ l :=
  ok.resolve_left id
theorem independent (a b c : Nat) (ok : distinctRoles a b c) : b ≠ a := Ne.symm ok.1
theorem representative (a b : Int) (h : a ≤ b) :
    a ≤ (a+b)/2 ∧ (a+b)/2 ≤ b := by omega
theorem crossing (x y : Bool) : (x != y) = true ↔ x ≠ y := by
  cases x <;> cases y <;> decide
example : distinctRoles 1 2 3 := by unfold distinctRoles; decide
example : ¬ distinctRoles 1 1 3 := by unfold distinctRoles; decide

-- Coverage of the reachable frontier assumes a total, deterministic step.
def closedUnder {S E : Type} (seen : S → Prop) (step : S → E → S) :=
  ∀ s e, seen s → seen (step s e)
theorem traces {S E : Type} (seen : S → Prop) (step : S → E → S)
    (h : closedUnder seen step) (s : S) (start : seen s) (xs : List E) :
    seen (xs.foldl step s) := by
  induction xs generalizing s with
  | nil => exact start
  | cons e es ih => exact ih _ (h s e start)
def observed (clean failed replay : Bool) := clean && failed && replay
theorem noCredit (a b : Bool) : observed a b false = false := by simp [observed]
example : observed true true true = true := rfl
