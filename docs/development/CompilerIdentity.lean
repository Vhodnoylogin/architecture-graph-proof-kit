-- Trusted compiler supplies the complete candidate set for a named symbol.
def admitted (candidates : List Nat) (body : Nat) (compiled localFile plain aligned : Bool) : Prop :=
  compiled ∧ localFile ∧ plain ∧ aligned ∧ candidates = [body]

theorem exact (m : List Nat) (b : Nat) (c l p a : Bool)
    (h : admitted m b c l p a) : m.length = 1 ∧ a = true := by
  rcases h with ⟨_, _, _, ha, rfl⟩
  exact ⟨rfl, ha⟩

example : admitted [7] 7 true true true true := by unfold admitted; simp
example : ¬ admitted [7,8] 7 true true true true := by unfold admitted; simp
example : ¬ admitted [7] 7 true true true false := by unfold admitted; simp
