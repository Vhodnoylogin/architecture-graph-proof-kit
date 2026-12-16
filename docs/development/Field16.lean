inductive Outcome where
  | ok | absent | timeout | failure | counterexample
  deriving DecidableEq
open Outcome
def retry (a b : Outcome) := if a = timeout then b else a
def admitted (current : Bool) (a b : Outcome) : Bool :=
  current && (a == ok || a == absent) && (b == ok || b == absent)
def verified (current : Bool) (a b : Outcome) : Bool :=
  current && a == ok && b == ok
theorem keepCounter (b : Outcome) : retry counterexample b = counterexample := rfl
theorem stale (a b : Outcome) : admitted false a b = false := rfl
theorem safe (a b : Outcome) (c : Bool) (h : verified c a b = true) :
    admitted c a b = true := by revert h; cases a <;> cases b <;> cases c <;> decide
theorem debt : admitted true absent ok = true ∧ verified true absent ok = false := by decide
def observe (reads : List (Nat × Bool)) (key : Nat) (allow : Bool) (data expected : List UInt8) :=
  reads = (if allow then [(key,true)] else []) ∧ data = expected
theorem exact (r : List (Nat × Bool)) (k : Nat) (b : Bool) (x y : List UInt8)
    (h : observe r k b x y) : x = y := h.2
theorem doubleRead (k : Nat) : ¬ observe [(k,true),(k,true)] k true [] [] := by simp [observe]
