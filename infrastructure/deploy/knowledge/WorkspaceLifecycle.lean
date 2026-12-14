/- Safety of the abstract transitions. Authority, filesystem identity, snapshot
   isolation and eventual scheduling of recovery are explicit assumptions. -/
namespace Workspace
structure Entry where
  owner : Nat
  below : Bool
  ordinary : Bool
  unique : Bool
  recorded : Bool
  referenced : Bool
  busy : Bool
  unchanged : Bool

def discard (who : Nat) (e : Entry) : Prop :=
  e.owner = who ∧ e.below ∧ e.ordinary ∧ e.unchanged ∧ ¬e.busy ∧
  ¬e.referenced ∧ (¬e.unique ∨ e.recorded)

theorem isolation (a b : Nat) (e : Entry) (diff : a ≠ b) (own : e.owner = b) :
    ¬discard a e := fun h => diff (h.1.symm.trans own)
theorem escape (a : Nat) (e : Entry) (h : ¬e.below ∨ ¬e.ordinary) :
    ¬discard a e := by
  intro d
  exact h.elim (fun n => n d.2.1) (fun n => n d.2.2.1)
theorem unsaved (a : Nat) (e : Entry) (u : e.unique) (p : ¬e.recorded) :
    ¬discard a e := by
  rintro ⟨_,_,_,_,_,_,hu | hs⟩
  · exact hu u
  · exact p hs
theorem live (a : Nat) (e : Entry) (h : e.referenced) : ¬discard a e :=
  fun d => d.2.2.2.2.2.1 h

structure State where
  leases : Nat
  done : Bool
  seen : Nat → Prop

def record (s : State) (k : Nat) : State :=
  { s with seen := fun i => i = k ∨ s.seen i }
def finishTask (s : State) : State := { s with leases := 0, done := true }
theorem repeatEnd (s : State) : finishTask (finishTask s) = finishTask s := rfl
theorem release (s : State) : (finishTask s).leases = 0 := rfl
theorem replay (s : State) (k : Nat) : record (record s k) k = record s k := by
  simp [record]
theorem parallel (s : State) (k j : Nat) :
    (record (record s k) j).seen k ∧ (record (record s k) j).seen j :=
  ⟨Or.inr (Or.inl rfl), Or.inl rfl⟩

structure Fact where
  verified : Bool
  available : Bool
  detail : Bool

def fold (f : Fact) := { f with detail := false }
def accepted (f : Fact) : Prop := f.verified ∧ f.available
theorem noUpgrade (f : Fact) : accepted (fold f) → accepted f := id
theorem unavailable (f : Fact) (h : ¬f.available) : ¬accepted f := fun a => h a.2

structure Root where
  repo : Nat
  graph : Nat
  path : Nat
def relocate (old candidate : Root) :=
  if old.repo = candidate.repo ∧ old.graph = candidate.graph then candidate else old
theorem identity (a b : Root) :
    (relocate a b).repo = a.repo ∧ (relocate a b).graph = a.graph := by
  unfold relocate
  split
  · rename_i h
    exact ⟨h.1.symm,h.2.symm⟩
  · exact ⟨rfl,rfl⟩
example : discard 7 ⟨7,true,true,false,false,false,false,true⟩ := by
  simp [discard]
end Workspace
