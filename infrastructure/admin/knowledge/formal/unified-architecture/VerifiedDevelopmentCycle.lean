namespace VerifiedDevelopmentCycle

-- Model verified receipts as observations of one candidate and one execution order.
structure TestReceipt (candidate : Nat) where
  checked : Nat
  sameCandidate : checked = candidate
  order : Nat
  exitCode : Nat
  passed : exitCode = 0

structure AcceptanceReceipt (candidate : Nat) (tested : TestReceipt candidate) where
  checked : Nat
  sameCandidate : checked = candidate
  order : Nat
  afterTest : tested.order < order
  exitCode : Nat
  passed : exitCode = 0

inductive Cycle (candidate : Nat) (applicable : Bool) : Nat → Type where
  | start : Cycle candidate applicable 0
  | model : Cycle candidate applicable 0 → Cycle candidate applicable 1
  | implement : Cycle candidate applicable 1 → Cycle candidate applicable 2
  | test : Cycle candidate applicable 2 → TestReceipt candidate → Cycle candidate applicable 3
  | accept : Cycle candidate applicable 3 → (tested : TestReceipt candidate) →
      AcceptanceReceipt candidate tested → Cycle candidate applicable 4
  | skip : Cycle candidate applicable 3 → applicable = false → Cycle candidate applicable 4
  | graph : Cycle candidate applicable 4 → Cycle candidate applicable 5
  | save : Cycle candidate applicable 5 → Cycle candidate applicable 6

def ready (candidate : Nat) : Cycle candidate true 6 :=
  let tested : TestReceipt candidate := ⟨candidate, rfl, 1, 0, rfl⟩
  .save (.graph (.accept (.test (.implement (.model .start)) tested) tested
    ⟨candidate, rfl, 2, by change 1 < 2; decide, 0, rfl⟩))

theorem saveHasTestEvidence {candidate : Nat} (saved : Cycle candidate true 6) :
    ∃ tested : TestReceipt candidate, Nonempty (AcceptanceReceipt candidate tested) := by
  cases saved with
  | save recorded =>
    cases recorded with
    | graph accepted =>
      cases accepted with
      | accept _ tested accepted => exact ⟨tested, ⟨accepted⟩⟩
      | skip _ impossible => contradiction

-- REQ-LOCAL-RESOURCE-ADMISSION: finitely budgeted admission is componentwise.
structure Budget where
  ram : Nat
  cpu : Nat
  vram : Nat

def fits (used request limit : Budget) : Prop :=
  used.ram + request.ram ≤ limit.ram ∧
  used.cpu + request.cpu ≤ limit.cpu ∧
  used.vram + request.vram ≤ limit.vram

theorem admittedWithinBudget (used request limit : Budget) (admit : fits used request limit) :
    used.ram + request.ram ≤ limit.ram ∧ used.cpu + request.cpu ≤ limit.cpu ∧
      used.vram + request.vram ≤ limit.vram := admit

theorem impossibleVramMutant : ¬ fits ⟨1, 1, 8⟩ ⟨1, 1, 5⟩ ⟨2, 2, 12⟩ := by
  intro admitted
  have impossible := (admittedWithinBudget ⟨1, 1, 8⟩ ⟨1, 1, 5⟩ ⟨2, 2, 12⟩ admitted).2.2
  nomatch impossible

theorem fitsWithOtherJobs : fits ⟨1, 1, 8⟩ ⟨1, 1, 0⟩ ⟨2, 2, 12⟩ := by
  unfold fits
  decide

#check ready 42
#print axioms saveHasTestEvidence
#print axioms admittedWithinBudget
#print axioms impossibleVramMutant
#print axioms fitsWithOtherJobs

end VerifiedDevelopmentCycle


namespace EvidenceBoundCycle

-- Natural numbers abstract stable content identities and monotonically increasing events.
structure Review (candidate localActor : Nat) where
  reviewed : Nat
  exact : reviewed = candidate
  actor : Nat
  independent : actor ≠ localActor
  approved : Bool
  accepted : approved = true

structure Test (candidate : Nat) where
  source : Nat
  exact : source = candidate
  requirement : Nat
  linkedToGraph : Prop
  traced : linkedToGraph
  accepts : Nat → Bool
  acceptedValue : Nat
  violatingValue : Nat
  positive : accepts acceptedValue = true
  negative : accepts violatingValue = false
  controlExit : Nat
  assertionFailure : controlExit = 1

inductive Cycle (candidate localActor : Nat) (applicable : Bool) : Nat → Type where
  | start : Cycle candidate localActor applicable 0
  | plan : Cycle candidate localActor applicable 0 → Cycle candidate localActor applicable 1
  | propose : Cycle candidate localActor applicable 1 → Cycle candidate localActor applicable 2
  | localReview : Cycle candidate localActor applicable 2 → Cycle candidate localActor applicable 3
  | recordTest : Cycle candidate localActor applicable 3 → Test candidate → Cycle candidate localActor applicable 4
  | primaryReview : Cycle candidate localActor applicable 4 → Review candidate localActor →
      Cycle candidate localActor applicable 5
  | accept : Cycle candidate localActor applicable 5 → applicable = true → Cycle candidate localActor applicable 6
  | skip : Cycle candidate localActor applicable 5 → applicable = false →
      Cycle candidate localActor applicable 6
  | save : Cycle candidate localActor applicable 6 → Cycle candidate localActor applicable 7

theorem readiness {candidate localActor applicable} (saved : Cycle candidate localActor applicable 7) :
    Nonempty (Test candidate) ∧ Nonempty (Review candidate localActor) := by
  cases saved with
  | save accepted =>
    cases accepted with
    | accept reviewed _ =>
      cases reviewed with
      | primaryReview tested review =>
        cases tested with
        | recordTest _ test => exact ⟨⟨test⟩, ⟨review⟩⟩
    | skip reviewed _ =>
      cases reviewed with
      | primaryReview tested review =>
        cases tested with
        | recordTest _ test => exact ⟨⟨test⟩, ⟨review⟩⟩

theorem assertionSeparates {candidate} (test : Test candidate) :
    test.acceptedValue ≠ test.violatingValue := by
  intro equal
  have onGood := test.positive
  rw [equal, test.negative] at onGood
  contradiction

theorem alwaysGreenRejected {candidate} (test : Test candidate)
    (alwaysGreen : ∀ value, test.accepts value = true) : False := by
  have onControl := alwaysGreen test.violatingValue
  rw [test.negative] at onControl
  contradiction

def completed : Cycle 9 1 true 7 :=
  let test : Test 9 := ⟨9, rfl, 3, True, True.intro, (· == 1), 1, 0, rfl, rfl, 1, rfl⟩
  let review : Review 9 1 := ⟨9, rfl, 2, by decide, true, rfl⟩
  .save (.accept (.primaryReview (.recordTest (.localReview (.propose (.plan .start))) test) review) rfl)

#check completed
#print axioms readiness
#print axioms assertionSeparates
#print axioms alwaysGreenRejected

end EvidenceBoundCycle

namespace ChatPreparation

-- One enrolled product and stable task with usable storage and valid inputs.
-- Concrete hooks establish those assumptions. A failed attempt leaves its phase unchanged.
inductive Phase where
  | assigned | isolated | started | context | decision | technicalPlan | proof | receipt | delegated
  deriving DecidableEq

inductive Step : Phase → Phase → Prop where
  | isolate : Step .assigned .isolated
  | start : Step .isolated .started
  | confirm : Step .started .context
  | register : Step .context .decision
  | prepare : Step .decision .technicalPlan
  | prove : Step .technicalPlan .proof
  | deliver : Step .proof .receipt
  | delegate : Step .receipt .delegated

def rank : Phase → Nat
  | .assigned => 0 | .isolated => 1 | .started => 2 | .context => 3 | .decision => 4
  | .technicalPlan => 5 | .proof => 6 | .receipt => 7 | .delegated => 8

theorem strictProgress {p q : Phase} (step : Step p q) : rank p < rank q := by
  cases step <;> decide

theorem unfinishedCanAdvance (p : Phase) (unfinished : p ≠ .delegated) : ∃ q, Step p q := by
  cases p with
  | assigned => exact ⟨_, .isolate⟩
  | isolated => exact ⟨_, .start⟩
  | started => exact ⟨_, .confirm⟩
  | context => exact ⟨_, .register⟩
  | decision => exact ⟨_, .prepare⟩
  | technicalPlan => exact ⟨_, .prove⟩
  | proof => exact ⟨_, .deliver⟩
  | receipt => exact ⟨_, .delegate⟩
  | delegated => exact False.elim (unfinished rfl)

theorem delegationRequiresDeliveredProof {p : Phase} (step : Step p .delegated) : p = .receipt := by
  cases step
  rfl

-- Negative control: the operation that registers the task incorrectly demands a later receipt.
def circular (p q : Phase) : Prop := Step p q ∧ (q = .decision → rank .receipt ≤ rank p)

theorem circularRegistrationStalls : ¬ ∃ q, circular .context q := by
  intro ⟨q, step, requiresLater⟩
  cases step
  exact (by decide : ¬ (rank .receipt ≤ rank .context)) (requiresLater rfl)

#print axioms strictProgress
#print axioms unfinishedCanAdvance
#print axioms delegationRequiresDeliveredProof
#print axioms circularRegistrationStalls

end ChatPreparation

namespace WorkerJournalLock

inductive Owner where
  | free | worker | save
  deriving DecidableEq

inductive Action where
  | acquire | readSnapshot | release | startModel | startSave | finishSave

-- Failure to take the non-reentrant journal lock is a wait/timeout. A read
-- requires actual ownership. Local inference does not touch the journal.
def step : Owner → Action → Option Owner
  | .free, .acquire => some .worker
  | .worker, .readSnapshot => some .worker
  | .worker, .release => some .free
  | .free, .startModel => some .free
  | .save, .startModel => some .save
  | .free, .startSave => some .save
  | .save, .finishSave => some .free
  | _, _ => none

def trace (owner : Owner) : List Action → Option Owner
  | [] => some owner
  | a :: tail => (step owner a).bind (fun next => trace next tail)

-- The primary collector owns its lock. The ordinary collector is called
-- under its caller's lock. Both routes have exactly one acquisition.
def collector (primary : Bool) : List Action :=
  if primary then [.acquire, .readSnapshot, .release] else [.readSnapshot]

def preflight (primary : Bool) : List Action :=
  if primary then collector true else [.acquire] ++ collector false ++ [.release]

theorem admittedWorkerCanStart (primary : Bool) :
    trace .free (preflight primary ++ [.startModel]) = some .free := by
  cases primary <;> rfl

theorem saveExcludedDuringSnapshot :
    trace .worker [.startSave] = none ∧ trace .save [.readSnapshot] = none := by
  exact ⟨rfl, rfl⟩

theorem saveCanFollowPreflight (primary : Bool) :
    trace .free (preflight primary ++ [.startSave, .startModel, .finishSave]) = some .free := by
  cases primary <;> rfl

-- Mutant matches the old call graph with an outer lock around primary collection.
theorem nestedPrimaryWaits : trace .free ([.acquire] ++ collector true ++ [.release]) = none := by
  rfl

#print axioms admittedWorkerCanStart
#print axioms saveExcludedDuringSnapshot
#print axioms saveCanFollowPreflight
#print axioms nestedPrimaryWaits

end WorkerJournalLock
