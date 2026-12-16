inductive Outcome where
  | absent | inaccessible | broken | pending | failed | counterexample | passed | stale
  deriving DecidableEq
open Outcome
inductive Decision where
  | prepare | unverified | modelChecked
  deriving DecidableEq
open Decision

def entry (current : Bool) (a b : Outcome) : Decision :=
  if !current then prepare
  else if a == passed && b == passed then modelChecked
  else if (a == absent || a == passed) && (b == absent || b == passed)
       then unverified else prepare

theorem exact (current : Bool) (a b : Outcome) :
    entry current a b = modelChecked ↔ current = true ∧ a = passed ∧ b = passed := by
  cases current <;> cases a <;> cases b <;> decide

theorem debt (current : Bool) (a b : Outcome) :
    entry current a b = unverified ↔ current = true ∧
    (a = absent ∨ b = absent) ∧ (a = absent ∨ a = passed) ∧
    (b = absent ∨ b = passed) := by
  cases current <;> cases a <;> cases b <;> decide

example : entry true passed absent = unverified := by decide
example : entry true passed passed = modelChecked := by decide
example : entry true absent counterexample = prepare := by decide
