-- Only predicate discrimination, not adequacy of the chosen requirement.
structure Check (α : Type) where
  accepts : α → Prop
  good : α
  bad : α
  observed : accepts good
  challenged : ¬ accepts bad

theorem discriminates {α : Type} (c : Check α) : c.good ≠ c.bad := by
  intro h
  exact c.challenged (h ▸ c.observed)

def equality : Check Nat := ⟨(· = 2), 2, 3, rfl, by decide⟩
example : ¬ ∃ c : Check Nat, c.accepts = (fun _ => True) := by
  rintro ⟨c, h⟩
  apply c.challenged
  rw [h]
  trivial

-- Sharing an oracle does not imply sharing inputs.
example : (2 : Nat) ≠ 3 ∧ (2 ≤ 4 ∧ 3 ≤ 4) := by decide
