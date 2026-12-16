def admit (bound fits busy : Bool) := bound && fits && !busy
theorem bounded (b f u : Bool) (h : admit b f u = true) : b = true ∧ f = true ∧ u = false := by
  cases b <;> cases f <;> cases u <;> simp_all [admit]

def claim (held : Option Nat) (owner : Nat) := held.getD owner
theorem noTakeover (a b : Nat) (h : a ≠ b) : claim (some a) b ≠ b := h
theorem freeClaim (a : Nat) : claim none a = a := rfl
