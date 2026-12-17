def boundTo (repo object expectedRepo expectedObject : Nat) : Prop :=
  repo = expectedRepo ∧ object = expectedObject

theorem substitution (r o a b : Nat) (bad : r ≠ a ∨ o ≠ b) : ¬ boundTo r o a b := by
  intro h
  exact bad.elim (fun n => n h.left) (fun n => n h.right)

theorem reachable : boundTo 1 2 1 2 := ⟨rfl,rfl⟩

theorem numberOnlyUnsafe : ¬ (∀ a b : Nat, boundTo a 7 b 7) := by
  intro h
  have x := (h 1 2).left
  contradiction

theorem checkoutExact (pin fetchHead : Nat) : (fun _ : Nat => pin) fetchHead = pin := rfl

theorem snapshot (encode : Nat → Nat) (decode : Nat → Nat)
    (lossless : ∀ x, decode (encode x) = x) (g : Nat) : decode (encode g) = g := lossless g


