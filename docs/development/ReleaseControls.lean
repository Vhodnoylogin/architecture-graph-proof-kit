-- A receipt describes execution of the full agreed set on a given candidate.
-- Assumes truthful process reports and stable files during execution.
def eligible (same exact clean : Bool) := same && exact && clean
theorem required (a b c : Bool) (ok : eligible a b c = true) :
    a = true ∧ b = true ∧ c = true := by
  simp [eligible] at ok
  exact ⟨ok.1.1, ok.1.2, ok.2⟩

example : eligible true true true = true := rfl
example : eligible true false true = false := rfl
example : eligible false true true = false := rfl
example : eligible true true false = false := rfl
