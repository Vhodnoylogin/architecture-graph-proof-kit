namespace TestDesign

-- Each pole has to be derived. Lack of a derivation is not a negative.
inductive Verdict where
  | allow | deny | missing | conflict
  deriving DecidableEq, Repr

open Verdict
def verdict (yes no : Bool) : Verdict :=
  match yes, no with
  | true, false => allow
  | false, true => deny
  | false, false => missing
  | true, true => conflict

def boundary (a b : Verdict) : Bool :=
  (a == allow && b == deny) || (a == deny && b == allow)

theorem oppositeOnly (a b : Verdict) : boundary a b = true ↔
    (a = allow ∧ b = deny) ∨ (a = deny ∧ b = allow) := by
  cases a <;> cases b <;> decide

def eligible (seenAllow seenDeny complete adjacent : Bool) : Bool :=
  seenAllow && seenDeny && complete && adjacent

theorem noVacuity (a b c d : Bool) : eligible a b c d = true ↔
    a = true ∧ b = true ∧ c = true ∧ d = true := by
  cases a <;> cases b <;> cases c <;> cases d <;> decide

-- Fixture preconditions: no previous live observer, available singleton,
-- the CLI is stopped before the first scan. Registration is distinct from exit code.
def registration (requested recorded : Bool) := requested == recorded
theorem missingStart : registration true false = false := rfl
example : registration true true = true := rfl
example : registration false false = true := rfl
example : registration false true = false := rfl

-- A retained directory is observed by reading the prior receipt, bindings
-- and draft bytes, independently of the address retained in the new record.
def intact (route receipt bindings draft : Bool) := route && receipt && bindings && draft
theorem mustKeepEveryInput (a b c d : Bool) : intact a b c d = true ↔
    a = true ∧ b = true ∧ c = true ∧ d = true := by
  cases a <;> cases b <;> cases c <;> cases d <;> decide
example : intact true true true true = true := rfl
example : intact true false true true = false := rfl
example : intact true true true false = false := rfl

end TestDesign
