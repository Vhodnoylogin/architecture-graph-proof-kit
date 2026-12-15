-- Losing an exclusive observation refutes replacement in this observation model.
def covers (original replacement : Nat → Prop) := ∀ x, original x → replacement x

theorem lost (a b : Nat → Prop) (x : Nat) (ha : a x) (hb : ¬ b x) :
    ¬ covers a b := fun h => hb (h x ha)

example : covers (fun x => x = 0) (fun x => x ≤ 1) := by
  intro x hx
  subst x
  decide

-- Equal path sets can hide differences in expected values.
example : covers (fun x => x = 0) (fun x => x = 0) ∧
    ¬ covers (fun x => x = 1) (fun x => x = 0) :=
  ⟨fun _ h => h, lost _ _ 1 rfl (by decide)⟩
