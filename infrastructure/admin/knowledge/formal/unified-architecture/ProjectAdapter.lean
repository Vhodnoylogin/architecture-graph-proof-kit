namespace ProjectAdapter

-- Identifiers represent exact values. The runtime checks the bytes and the manifest.
structure Pin where
  project : Nat
  sourceCommit : Nat
  archiveHash : Nat

structure Request where
  project : Nat
  operation : Nat
  kind : Nat

structure Adapter where
  gitPin : Pin
  localPin : Pin
  archive : Pin
  manifestProject : Nat
  version : Nat
  declares : Nat → Nat → Prop
  filesVerified : Prop

structure Verified (req : Request) (a : Adapter) : Prop where
  pinned : a.gitPin.project = req.project
  installed : a.localPin = a.gitPin
  exact : a.archive = a.localPin
  belongs : a.manifestProject = a.archive.project
  supported : a.version = 1
  declared : a.declares req.operation req.kind
  verified : a.filesVerified

-- The client and core classify ordinary and reserved operations first.
inductive CoreOp where
  | read | edit | graph | localCommit | stop

inductive Input where
  | core (op : CoreOp)
  | explicitProject (req : Request)

inductive Outcome where
  | ordinary | started | confirmed | unknown

-- One request, including its one worker attempt. A new user request is a new trace.
inductive Step (available : CoreOp → Prop) (adapter : Option Adapter) :
    Input → Option Outcome → Outcome → Prop where
  | core {op} : available op → Step available adapter (.core op) none .ordinary
  | start {req a} : adapter = some a → Verified req a →
      Step available adapter (.explicitProject req) none .started
  | finish {req} : Step available adapter (.explicitProject req) (some .started) .confirmed
  | lost {req} : Step available adapter (.explicitProject req) (some .started) .unknown

theorem availableWithoutExtension (available : CoreOp → Prop) (op : CoreOp)
    (ready : available op) : Step available none (.core op) none .ordinary :=
  .core ready

theorem coreRouteIndependent (available : CoreOp → Prop) (a b : Option Adapter)
    (op : CoreOp) (outcome : Outcome) (step : Step available a (.core op) none outcome) :
    outcome = .ordinary ∧ Step available b (.core op) none outcome := by
  cases step with
  | core ready => exact ⟨rfl, .core ready⟩

theorem dispatchRequiresExactProject (available : CoreOp → Prop) (a : Adapter) (req : Request)
    (step : Step available (some a) (.explicitProject req) none .started) :
    a.manifestProject = req.project := by
  cases step with
  | start installed checked =>
    cases installed
    exact checked.belongs.trans ((congrArg Pin.project
      (checked.exact.trans checked.installed)).trans checked.pinned)

theorem dispatchRequiresExactRelease (available : CoreOp → Prop) (a : Adapter) (req : Request)
    (step : Step available (some a) (.explicitProject req) none .started) :
    a.archive = a.gitPin ∧ a.filesVerified := by
  cases step with
  | start installed checked =>
    cases installed
    exact ⟨checked.exact.trans checked.installed, checked.verified⟩

theorem dispatchRequiresDeclaredOperation (available : CoreOp → Prop) (a : Adapter) (req : Request)
    (step : Step available (some a) (.explicitProject req) none .started) :
    a.version = 1 ∧ a.declares req.operation req.kind := by
  cases step with
  | start installed checked =>
    cases installed
    exact ⟨checked.supported, checked.declared⟩

theorem verifiedRequestReachable (available : CoreOp → Prop) :
    ∃ a : Adapter, Step available (some a) (.explicitProject ⟨42, 8, 3⟩) none .started := by
  let pin : Pin := ⟨42, 127, 431⟩
  let a : Adapter := ⟨pin, pin, pin, 42, 1, fun op kind => op = 8 ∧ kind = 3, True⟩
  exact ⟨a, .start rfl ⟨rfl, rfl, rfl, rfl, rfl, ⟨rfl, rfl⟩, True.intro⟩⟩

theorem unknownStopsWithoutRetry (available : CoreOp → Prop) (a : Option Adapter)
    (input : Input) (result : Outcome) : ¬ Step available a input (some .unknown) result := by
  intro step
  cases step

end ProjectAdapter

#print axioms ProjectAdapter.availableWithoutExtension
#print axioms ProjectAdapter.coreRouteIndependent
#print axioms ProjectAdapter.dispatchRequiresExactProject
#print axioms ProjectAdapter.dispatchRequiresExactRelease
#print axioms ProjectAdapter.dispatchRequiresDeclaredOperation
#print axioms ProjectAdapter.verifiedRequestReachable
#print axioms ProjectAdapter.unknownStopsWithoutRetry
