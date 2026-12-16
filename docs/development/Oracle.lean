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

-- Model of a trusted worker receipt. Equality abstracts digest matching.
def boundCounts (saved observed challenged : Nat) :=
  observed = saved ∧ challenged = observed

theorem exactCount {s o c : Nat} (h : boundCounts s o c) : c = s :=
  h.2.trans h.1

example : boundCounts 10029 10029 10029 := ⟨rfl, rfl⟩
example : ¬ boundCounts 10029 10038 10038 := by
  intro h
  have := exactCount h
  contradiction
