-- A candidate allocation must satisfy every selected minimum.
def combined (a b : Nat) := max a b

theorem meetsBoth (a b n : Nat) : combined a b ≤ n ↔ a ≤ n ∧ b ≤ n := by
  unfold combined
  omega

theorem stable (a b : Nat) : combined a b = combined b a := by unfold combined; omega

theorem independent {α : Type} (author : α) (critics : List α)
    (h : author ∉ critics) (x : α) (hx : x ∈ critics) : x ≠ author := by
  intro he
  exact h (he ▸ hx : author ∈ critics)

example : combined 1 2 = 2 := by decide
