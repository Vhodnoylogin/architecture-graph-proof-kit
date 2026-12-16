-- An independent report advances only Git. Preserve all three Dolt positions.
structure State where
  git : Nat
  base : Nat
  staged : Nat
  working : Nat

def report (s : State) (revision : Nat) := {s with git := revision}
def removable (hasFiles dirty : Bool) := !hasFiles || !dirty

theorem stable (s : State) (n : Nat) :
    (report s n).base = s.base ∧ (report s n).staged = s.staged ∧
    (report s n).working = s.working := ⟨rfl,rfl,rfl⟩

example : removable false true = true := rfl
example : removable true true = false := rfl
example : (report ⟨1,2,3,4⟩ 5).base ≠ 4 := by decide
