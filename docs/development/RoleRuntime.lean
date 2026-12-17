structure Request where
  adopted : Bool
  qualified : Bool
  fits : Bool
  free : Bool
  delegated : Bool

def allowed (r : Request) : Bool :=
  r.adopted && r.qualified && r.fits && (!r.free || r.delegated)

theorem safe (r : Request) (h : allowed r = true) :
    r.adopted = true ∧ r.qualified = true ∧ r.fits = true ∧
    (r.free = true → r.delegated = true) := by
  simp [allowed] at h
  grind

example : allowed ⟨true,true,true,false,false⟩ = true := by decide
example : allowed ⟨true,true,true,true,false⟩ = false := by decide
