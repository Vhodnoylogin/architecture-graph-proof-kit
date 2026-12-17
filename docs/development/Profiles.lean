-- Abstract one procedure. Values are exact bodies, including prerequisites.
inductive Choice where
  | keep | propose | conflict
  deriving DecidableEq

def decideUpdate (base localBody incoming : Nat) : Choice :=
  if incoming = base then .keep
  else if localBody = base then .propose
  else .conflict

theorem preserveLocal (b l i : Nat) (dirty : l ≠ b) :
    decideUpdate b l i ≠ .propose := by
  by_cases h : i = b <;> simp [decideUpdate, dirty, h]
theorem unchanged (b l : Nat) : decideUpdate b l b = .keep := by
  simp [decideUpdate]
example : decideUpdate 0 0 1 = .propose := by decide
example : decideUpdate 0 2 1 = .conflict := by decide
example : decideUpdate 0 2 1 ≠ .propose := by decide
