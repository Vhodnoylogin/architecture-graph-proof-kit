structure State where
  rows : Nat → Option Nat
  approved : Nat → Bool
  deriving Inhabited

def put (s : State) (k v : Nat) : State :=
  {s with rows := fun i => if i = k then some v else s.rows i}

theorem isolation (s : State) (k v j : Nat) (h : j ≠ k) :
    (put s k v).rows j = s.rows j := by simp [put,h]

theorem noGrant (s : State) (k v : Nat) :
    (put s k v).approved = s.approved := rfl

theorem retry (s : State) (k v : Nat) :
    put (put s k v) k v = put s k v := by
  simp [put]
  funext i
  by_cases h : i = k <;> simp [h]

theorem independent (s : State) (k v j w : Nat) (h : j ≠ k) :
    put (put s k v) j w = put (put s j w) k v := by
  unfold put
  congr 1
  funext i
  by_cases e : i = j
  · simp [e,h]
  · simp [e]

def cas (base now : Option Nat) (v : Nat) :=
  if base = now ∨ now = some v then some v else none

theorem conflict (a b v : Nat) (h : a ≠ b) (n : b ≠ v) :
    cas (some a) (some b) v = none := by simp [cas,h,n]

inductive Phase | intent | dolt | git | published deriving DecidableEq
def recover : Phase → Phase
  | .intent => .dolt
  | .dolt => .git
  | _ => .published
theorem converge (p : Phase) : recover (recover (recover p)) = .published := by
  cases p <;> rfl
