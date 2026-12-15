namespace AssertionEvidence

inductive Observation where
  | passed | targeted | unresolved
  deriving DecidableEq, Repr

inductive Finding where
  | detected | survived | diagnostic | inconclusive
  deriving DecidableEq, Repr

open Observation Finding

-- Observations assume an unchanged test, a unique executed statement,
-- the intended tracked module and exactly one test run in a fresh process.
def classify (baseline control normalizedBase normalizedControl : Observation) : Finding :=
  match baseline, control, normalizedBase, normalizedControl with
  | passed, targeted, passed, targeted => detected
  | passed, targeted, passed, passed => diagnostic
  | passed, passed, passed, passed => survived
  | _, _, _, _ => inconclusive

theorem requiresBothFailures (a b c d : Observation) :
    classify a b c d = detected ↔
    a = passed ∧ b = targeted ∧ c = passed ∧ d = targeted := by
  cases a <;> cases b <;> cases c <;> cases d <;> decide

theorem preservedBehavior (a b : Observation) :
    classify a b passed passed ≠ detected := by
  cases a <;> cases b <;> decide

example : classify passed targeted passed targeted = detected := rfl
example : classify passed targeted passed passed = diagnostic := rfl
example : classify passed passed passed passed = survived := rfl
example : classify passed unresolved passed targeted = inconclusive := rfl

end AssertionEvidence
