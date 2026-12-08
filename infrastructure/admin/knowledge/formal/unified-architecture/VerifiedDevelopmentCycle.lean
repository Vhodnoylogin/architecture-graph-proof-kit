namespace VerifiedDevelopmentCycle

-- REQ-CYCLE-ORDER: the evidence for every stage is bound to one candidate.
inductive Cycle (candidate : Nat) : Nat → Type where
  | start : Cycle candidate 0
  | model : Cycle candidate 0 → Cycle candidate 1
  | implement : Cycle candidate 1 → Cycle candidate 2
  | test : Cycle candidate 2 → Cycle candidate 3
  | accept : Cycle candidate 3 → (scenarioApplicable : Bool) → Cycle candidate 4
  | graph : Cycle candidate 4 → Cycle candidate 5
  | save : Cycle candidate 5 → Cycle candidate 6

def ready (candidate : Nat) : Cycle candidate 6 :=
  .save (.graph (.accept (.test (.implement (.model .start))) true))

theorem saveHasTestEvidence {candidate : Nat} (saved : Cycle candidate 6) :
    Nonempty (Cycle candidate 3) := by
  cases saved with
  | save recorded =>
    cases recorded with
    | graph accepted =>
      cases accepted with
      | accept tested _ => exact ⟨tested⟩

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
    used.vram + request.vram ≤ limit.vram := admit.2.2

theorem impossibleVramMutant : ¬ fits ⟨1, 1, 8⟩ ⟨1, 1, 5⟩ ⟨2, 2, 12⟩ := by
  intro admitted
  have impossible := admittedWithinBudget ⟨1, 1, 8⟩ ⟨1, 1, 5⟩ ⟨2, 2, 12⟩ admitted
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
