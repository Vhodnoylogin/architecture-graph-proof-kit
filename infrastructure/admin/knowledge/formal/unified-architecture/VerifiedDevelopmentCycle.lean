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
