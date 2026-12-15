-- Independent specification. Axis x determines permission, y is irrelevant.
def completeDecision (yes no : Bool) := yes != no
theorem signedCases (x : Bool) :
    completeDecision x (!x) = true ∧ completeDecision x x = false := by
  cases x <;> decide

def accepts (lo hi x : Int) : Prop := lo ≤ x ∧ x ≤ hi
theorem transitions (l h : Int) (ok : l ≤ h) :
    ¬ accepts l h (l-1) ∧ accepts l h l ∧ accepts l h h ∧
    ¬ accepts l h (h+1) := by unfold accepts; omega
theorem central (l h : Int) (ok : l ≤ h) : accepts l h ((l+h)/2) := by
  unfold accepts
  omega
example : accepts (-9) 9 0 := by unfold accepts; decide
example : ¬ accepts 5 5 6 := by unfold accepts; decide

