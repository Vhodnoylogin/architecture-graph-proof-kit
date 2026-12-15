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
-- One serialized host row per checkout. No takeover by timeout.
inductive Slot where
  | idle
  | held (task : Nat)
  | recovery (task : Nat)
  deriving DecidableEq

def claim (t : Nat) : Slot → Slot
  | .idle => .held t
  | other => other

def giveBack (t : Nat) (dirty unique : Bool) : Slot → Slot
  | .held owner => if owner = t then
      (if dirty || unique then .recovery t else .idle) else .held owner
  | other => other

theorem singleOwner (slot : Slot) (a b : Nat) (x : slot = .held a)
    (y : slot = .held b) : a = b := Slot.held.inj (x.symm.trans y)
theorem noTakeover (a b : Nat) : claim b (.held a) = .held a := rfl
theorem protectedReturn (t : Nat) (d u : Bool) (risk : d || u) :
    giveBack t d u (.held t) = .recovery t := by simp [giveBack,risk]
theorem foreignReturn (a b : Nat) (d u : Bool) (diff : a ≠ b) :
    giveBack b d u (.held a) = .held a := by simp [giveBack,diff]
theorem reuseSlot (a b : Nat) :
    claim b (giveBack a false false (.held a)) = .held b := by simp [giveBack,claim]
-- A physical address is not a Git or Dolt identity.
structure Pair where
  project : Nat
  git : Nat
  dolt : Nat
  deriving DecidableEq
structure Location where
  pair : Pair
  path : Nat
def rebind (current candidate : Location) :=
  if current.pair = candidate.pair then candidate else current
theorem stablePair (a b : Location) : (rebind a b).pair = a.pair := by
  unfold rebind
  split
  · rename_i h
    exact h.symm
  · rfl
def visible (hasCheckpoint : Nat → Prop) (p : Pair) : Prop := hasCheckpoint p.dolt
theorem missingCheckpoint (has : Nat → Prop) (p : Pair) (h : ¬has p.dolt) :
    ¬visible has p := h
theorem pathIndependent (has : Nat → Prop) (a b : Location) :
    visible has (rebind a b).pair ↔ visible has a.pair := by rw [stablePair]
structure DraftRoots where
  base : Nat
  staged : Nat
  working : Nat
  deriving DecidableEq

def recovered (gitOk : Bool) (expected replay : DraftRoots) : Prop :=
  gitOk ∧ expected = replay

theorem retainedLayers (ok : Bool) (a b : DraftRoots) (h : recovered ok a b) :
    ok ∧ a.base = b.base ∧ a.staged = b.staged ∧ a.working = b.working := by
  obtain ⟨g, rfl⟩ := h
  exact ⟨g, rfl, rfl, rfl⟩
example : recovered true ⟨1,2,3⟩ ⟨1,2,3⟩ := ⟨rfl,rfl⟩
example : ¬ recovered true ⟨1,2,3⟩ ⟨1,3,2⟩ := by simp [recovered]
example : ¬ recovered false ⟨1,2,3⟩ ⟨1,2,3⟩ := by simp [recovered]
def retire (saved idle : Bool) (uses : List Bool) : Prop :=
  saved ∧ idle ∧ uses ≠ [] ∧ ∀ expired ∈ uses, expired = true
theorem sharedRetention (s i : Bool) (u : List Bool) (h : false ∈ u) :
    ¬ retire s i u := fun r => Bool.false_ne_true (r.2.2.2 false h)
example : retire true true [true,true] := by simp [retire]
example : ¬ retire true true [] := by simp [retire]
example : ¬ retire false true [true] := by simp [retire]
-- The project operator consumes a specific owner's end request.
-- "seal" abstracts a digest of the task identity, captured groups and result.
structure Deferred where
  requestDigest : Option Nat
  current : Nat
  reportValid : Bool
  idle : Bool

def canFinish (d : Deferred) : Prop :=
  d.requestDigest = some d.current ∧ d.reportValid ∧ d.idle

def reopen (d : Deferred) := { d with requestDigest := none }

theorem resumeCancels (d : Deferred) : ¬ canFinish (reopen d) := by
  simp [canFinish,reopen]
theorem changedState (d : Deferred) (n : Nat) (h : d.requestDigest = some n)
    (changed : n ≠ d.current) : ¬ canFinish d := by
  intro ok
  exact changed (Option.some.inj (h.symm.trans ok.1))
theorem noForeignActiveCleanup (d : Deferred) (busy : ¬ d.idle) :
    ¬ canFinish d := fun h => busy h.2.2
example : canFinish ⟨some 2,2,true,true⟩ := by simp [canFinish]
example : ¬ canFinish ⟨some 2,2,false,true⟩ := by simp [canFinish]
-- No clock event may consume unfinished pages or displace their owner.
inductive DeliveryEvent where
  | clock (timestamp : Nat)
  | confirm (token : Nat)
  | replace (token : Nat)

def nextPayload (token : Nat) : DeliveryEvent → Option Nat
  | .clock _ => some token
  | .confirm t => if t = token then none else some token
  | .replace t => some t

theorem clockPreservesPayload (token timestamp : Nat) :
    nextPayload token (.clock timestamp) = some token := rfl
theorem onlyMatchingConfirmation (token : Nat) (event : DeliveryEvent)
    (cleared : nextPayload token event = none) : event = .confirm token := by
  cases event with
  | clock => contradiction
  | replace => contradiction
  | confirm t =>
    by_cases matchToken : t = token
    · rw [matchToken]
    · simp [nextPayload, matchToken] at cleared
example : nextPayload 1 (.confirm 1) = none := rfl
example : nextPayload 1 (.confirm 2) ≠ none := by decide
example : nextPayload 1 (.replace 2) = some 2 := rfl
-- A prefix identifies the exact task, inputs, role evidence and composed proposal.
-- Validation and collision resistance of identities are implementation assumptions.
inductive ReviewState where
  | criticFailed | needsRevision | waitingPrimary | other
  deriving DecidableEq
structure ReviewAttempt where
  prefixId : Nat
  verified : Bool
  state : ReviewState
  deriving DecidableEq

def retryCritic (old : ReviewAttempt) (current : Nat) (explicit ready : Bool) :
    Option ReviewAttempt :=
  if explicit && old.verified && old.state == .criticFailed && old.prefixId == current then
    some {old with state := if ready then .waitingPrimary else .needsRevision}
  else none

theorem retryKeepsPrefix (a b : ReviewAttempt) (n : Nat) (request ready : Bool)
    (h : retryCritic a n request ready = some b) :
    request = true ∧ a.verified = true ∧ a.state = .criticFailed ∧
    a.prefixId = n ∧ b.prefixId = a.prefixId ∧
    (b.state = .waitingPrimary ∨ b.state = .needsRevision) := by
  cases ready <;> simp [retryCritic] at h <;> obtain ⟨⟨⟨⟨q,v⟩,s⟩,p⟩,rfl⟩ := h <;>
    simp [q,v,s,p]

example : retryCritic ⟨1,true,.criticFailed⟩ 1 true true =
    some ⟨1,true,.waitingPrimary⟩ := rfl
example : retryCritic ⟨1,true,.needsRevision⟩ 1 true true = none := rfl
example : retryCritic ⟨1,true,.criticFailed⟩ 2 true true = none := rfl
example : retryCritic ⟨1,true,.criticFailed⟩ 1 false true = none := rfl
example : retryCritic ⟨1,false,.criticFailed⟩ 1 true true = none := rfl
-- Registration cannot grant periodic authority. Only a direct request can.
inductive WatchMode where
  | idle | legacy | stopping | requested
  deriving DecidableEq
inductive WatchAction where
  | enroll | event | scan | stop | explicitStart
  deriving DecidableEq
def watchAfter (mode : WatchMode) : WatchAction → WatchMode
  | .explicitStart => .requested
  | .stop => .stopping
  | .scan => mode
  | _ => if mode == .legacy then .stopping else mode

theorem watchRequiresRequest (mode : WatchMode) (action : WatchAction)
    (newWatch : watchAfter mode action = .requested)
    (fresh : mode ≠ .requested) : action = .explicitStart := by
  cases mode <;> cases action <;> simp_all [watchAfter]
example : watchAfter .legacy .enroll = .stopping := rfl
example : watchAfter .requested .enroll = .requested := rfl
example : watchAfter .idle .event ≠ .requested := by decide
example : watchAfter .stopping .scan = .stopping := rfl
example : watchAfter .idle .explicitStart = .requested := rfl
end Workspace

namespace RequirementReview
-- A scope maps immutable claim IDs to their active revisions. A replacement
-- retires only one revision. Derived facts are recomputed from this scope.
def retire (active : Nat → Bool) (old k : Nat) := if k = old then false else active k
def replace (active : Nat → Bool) (old fresh k : Nat) :=
  if k = fresh then true else retire active old k
theorem retiredNotActive (a : Nat → Bool) (old fresh : Nat) (distinct : old ≠ fresh) :
    replace a old fresh old = false := by simp [replace, retire, distinct]
theorem otherUnchanged (a : Nat → Bool) (old fresh k : Nat)
    (different : k ≠ old) (different' : k ≠ fresh) : replace a old fresh k = a k := by
  simp [replace, retire, different, different']
def clear (support oppose : Bool) := support && !oppose
theorem conflictNeverClear (s : Bool) : clear s true = false := by simp [clear]
theorem missingNeverClear (o : Bool) : clear false o = false := by simp [clear]
example : clear true false = true := rfl
example : replace (fun _ => true) 1 2 1 = false := rfl
example : replace (fun _ => false) 1 2 2 = true := rfl
end RequirementReview

namespace PackageSwitch
-- Roots have independent data. The only publication point is one atomic
-- replacement of the host routing record under a per-project writer lease.
inductive Route where
  | original | candidate
  deriving DecidableEq
structure Check where
  requested : Bool
  rehearsed : Bool
  sameEvidence : Bool
  idle : Bool
  generation : Nat
  expected : Nat
def selectRoute (now target : Route) (c : Check) :=
  if c.requested && c.rehearsed && c.sameEvidence && c.idle &&
      c.generation == c.expected then target else now

theorem changeNeedsEvidence (now target : Route) (c : Check)
    (moved : selectRoute now target c ≠ now) :
    c.requested = true ∧ c.rehearsed = true ∧ c.sameEvidence = true ∧ c.idle = true ∧
    c.generation = c.expected := by
  unfold selectRoute at moved
  split at moved
  · rename_i h
    simp only [Bool.and_eq_true, beq_iff_eq] at h
    exact ⟨h.1.1.1.1,h.1.1.1.2,h.1.1.2,h.1.2,h.2⟩
  · contradiction

theorem publicationReplay (target : Route) (c : Check) :
    selectRoute target target c = target := by simp [selectRoute]
example : selectRoute .original .candidate ⟨true,true,true,true,1,1⟩ = .candidate := rfl
example : selectRoute .candidate .original ⟨true,true,true,true,2,2⟩ = .original := rfl
example : selectRoute .original .candidate ⟨true,true,true,true,2,1⟩ = .original := rfl
example : selectRoute .original .candidate ⟨true,true,true,false,1,1⟩ = .original := rfl
end PackageSwitch
