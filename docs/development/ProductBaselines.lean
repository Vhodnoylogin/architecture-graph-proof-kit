abbrev Registry := Nat → Option Nat

def accept (old proposed : Registry) (selected : Nat → Bool)
    (signed unchanged : Bool) : Registry :=
  fun p => if signed && unchanged && selected p then proposed p else old p

theorem isolated (a b : Registry) (s : Nat → Bool) (p : Nat) (h : s p = false)
    (ok fresh : Bool) : accept a b s ok fresh p = a p := by simp [accept,h]

theorem noGrant (a b : Registry) (s : Nat → Bool) (ok fresh : Bool)
    (h : ok = false ∨ fresh = false) : accept a b s ok fresh = a := by
  funext p
  rcases h with h | h <;> simp [accept,h]

theorem batch (a b : Registry) (s : Nat → Bool) (p : Nat) (h : s p = true) :
    accept a b s true true p = b p := by simp [accept,h]

def current (approved observed : Nat → Nat) (uses : Nat → Prop) :=
  ∀ k, uses k → approved k = observed k

theorem affected (a b : Nat → Nat) (uses : Nat → Prop) (k : Nat)
    (hk : uses k) (hd : a k ≠ b k) : ¬current a b uses :=
  fun h => hd (h k hk)

theorem shared (a b : Nat → Nat) (p q : Nat → Prop) (k : Nat)
    (hp : p k) (hq : q k) (h : a k ≠ b k) :
    ¬current a b p ∧ ¬current a b q :=
  ⟨affected a b p k hp h, affected a b q k hq h⟩

theorem unrelated (a b : Nat → Nat) (p : Nat → Prop) (k : Nat)
    (h : ¬p k) (same : ∀ i, i ≠ k → a i = b i) : current a b p :=
  fun i hi => same i (fun e => h (e ▸ hi))
