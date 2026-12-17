def eligible (children : List Bool) (checks : List (Bool × Bool)) (recorded linked : Bool) :=
  recorded && linked && children.all id && !checks.isEmpty && checks.all (fun p => p.1 && p.2)
theorem complete (c : List Bool) (p : List (Bool × Bool)) (r l : Bool)
    (h : eligible c p r l = true) :
    (∀ x ∈ c, x = true) ∧ (∀ x ∈ p, x.1 = true ∧ x.2 = true) := by
  simp [eligible] at h
  constructor
  · intro x hx
    cases x
    · exact False.elim (h.1.1.2 hx)
    · rfl
  · simpa using h.2
example : eligible [true] [(true,true),(true,true)] true true = true := rfl
example : eligible [false] [(true,true)] true true = false := rfl
example : eligible [] [(true,true),(true,false)] true true = false := rfl
example : eligible [] [] true true = false := rfl
def usable (requested offered : List Nat) (fits pinned passed : Bool) :=
  fits && pinned && passed && requested.all (fun k => offered.contains k)
theorem covered (r o : List Nat) (a b c : Bool) (h : usable r o a b c = true) :
    ∀ x ∈ r, x ∈ o := by
  simp [usable] at h
  exact h.2
example : usable [1,2] [1] true true true = false := rfl
