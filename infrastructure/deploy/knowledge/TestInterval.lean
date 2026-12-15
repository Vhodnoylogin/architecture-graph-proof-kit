namespace TestInterval

-- Mathematical integers. A rejection must leave the observed state unchanged.
def inside (lo hi x : Int) : Bool := decide (lo ≤ x ∧ x ≤ hi)

def agrees (lo hi x : Int) (accepted same : Bool) : Bool :=
  (accepted == inside lo hi x) && (accepted || same)

def points (lo hi : Int) : List Int :=
  [lo - 1, lo, lo + 1, hi - 1, hi, hi + 1]

theorem edges (lo hi : Int) (ok : lo ≤ hi) :
    inside lo hi (lo - 1) = false ∧ inside lo hi lo = true ∧
    inside lo hi hi = true ∧ inside lo hi (hi + 1) = false := by
  simp [inside, ok]
  omega

theorem rejectIsStable (lo hi x : Int) (outside : x < lo ∨ hi < x)
    (accepted same : Bool) :
    agrees lo hi x accepted same = true ↔ accepted = false ∧ same = true := by
  have h : ¬(lo ≤ x ∧ x ≤ hi) := by omega
  cases accepted <;> cases same <;> simp [agrees,inside,h]

theorem everyCrossing (lo hi x : Int) (ok : lo ≤ hi) :
    (inside lo hi x ≠ inside lo hi (x+1)) ↔ x = lo-1 ∨ x = hi := by
  unfold inside
  by_cases left : lo ≤ x ∧ x ≤ hi <;> simp [left] <;> omega

theorem sampledCrossing (lo hi x : Int) (ok : lo ≤ hi)
    (crossing : inside lo hi x ≠ inside lo hi (x+1)) :
    x ∈ points lo hi ∧ x + 1 ∈ points lo hi := by
  rw [everyCrossing lo hi x ok] at crossing
  rcases crossing with h | h <;> subst x <;> simp [points]

theorem extension (lo hi x : Int) (ok : lo ≤ hi) :
    (inside lo hi x ≠ inside lo (hi+1) x) ↔ x = hi+1 := by
  unfold inside
  by_cases left : lo ≤ x ∧ x ≤ hi <;> simp [left] <;> omega

example : agrees 1 3 3 true false = true := rfl
example : agrees 1 3 3 false true = false := rfl
example : agrees 1 3 4 false false = false := rfl
example : agrees 1 3 4 false true = true := rfl
example : agrees 1 4 4 true false = true := rfl

end TestInterval
