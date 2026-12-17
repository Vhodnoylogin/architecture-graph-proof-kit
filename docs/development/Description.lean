def verdict (current unresolved failed missing : Bool) : Nat :=
  if !current || unresolved || failed then 0 else if missing then 1 else 2

theorem no_override (c u m : Bool) : verdict c u true m = 0 := by
  simp [verdict]
theorem strict (c u f m : Bool) (h : verdict c u f m = 2) :
    c = true ∧ u = false ∧ f = false ∧ m = false := by
  revert h
  cases c <;> cases u <;> cases f <;> cases m <;> decide
example : verdict true false false false = 2 := rfl
example : verdict true false false true = 1 := rfl
example : verdict false false false false = 0 := rfl
