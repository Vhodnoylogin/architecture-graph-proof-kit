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
-- Readers can overlap. Eviction and an active reader are mutually exclusive.
structure Cache where
  readers : Nat
  evicting : Bool
def valid (c : Cache) : Prop := c.evicting → c.readers = 0
def enter (c : Cache) := if c.evicting then c else { c with readers := c.readers + 1 }
def trim (c : Cache) := if c.readers = 0 then { c with evicting := true } else c
theorem safeRead (c : Cache) (h : valid c) : valid (enter c) := by
  unfold enter
  split
  · exact h
  · rename_i no
    exact fun busy => False.elim (no busy)
theorem safeTrim (c : Cache) (h : valid c) : valid (trim c) := by
  unfold trim
  split
  · rename_i zero
    exact fun _ => zero
  · exact h

-- A chunk is replayable only over its original, unchanged identities.
def chunkAllowed (a : Nat) (xs : List Entry) : Prop := ∀ e ∈ xs, discard a e
theorem prefixSafe (a : Nat) (xs ys : List Entry) (h : chunkAllowed a (xs ++ ys)) :
    chunkAllowed a xs ∧ chunkAllowed a ys := by
  constructor
  · exact fun e he => h e (List.mem_append.mpr (Or.inl he))
  · exact fun e he => h e (List.mem_append.mpr (Or.inr he))
theorem changed (a : Nat) (e : Entry) (h : ¬e.unchanged) : ¬discard a e :=
  fun d => h d.2.2.2.1
-- A report in a different branch cannot discharge a prerequisite.
def complete (needs : List Nat) (seen : Nat → Prop) : Prop := ∀ i ∈ needs, seen i
theorem missingPrerequisite (needs : List Nat) (seen : Nat → Prop) (k : Nat)
    (required : k ∈ needs) (absent : ¬seen k) : ¬ complete needs seen :=
  fun ok => absent (ok k required)
theorem unrelated (needs : List Nat) (s : State) (k j : Nat)
    (diff : k ≠ j) (required : k ∈ needs) (absent : ¬s.seen k) :
    ¬ complete needs (record s j).seen :=
  missingPrerequisite needs (record s j).seen k required
    (fun h => h.elim diff absent)
end Workspace
