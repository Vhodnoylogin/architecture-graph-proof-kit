structure Rule where
  project : String
  adopted : Bool
  depsReady : Bool

def eligible (p : String) (r : Rule) : Prop :=
  r.project = p ∧ r.adopted = true ∧ r.depsReady = true

theorem isolation (p q : String) (r : Rule) (h : eligible p r)
    (other : p ≠ q) : ¬ eligible q r := by
  intro x
  exact other (h.1.symm.trans x.1)

theorem proposal (p : String) (r : Rule) (h : r.adopted = false) : ¬ eligible p r := by
  intro x
  have a := x.2.1
  simp [h] at a

example : eligible "p" ⟨"p", true, true⟩ := by simp [eligible]
