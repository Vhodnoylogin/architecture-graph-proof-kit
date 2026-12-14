namespace AdvisoryWorkflow

inductive Role where
  | primary | researcher | developer | critic
  deriving DecidableEq

inductive Finding where
  | missing | contradicted | unreachable | proved
  deriving DecidableEq

def ordinaryWork (ownerAllows nativeAllows : Prop) : Prop :=
  ownerAllows ∧ nativeAllows

def mayDelegate (role : Role) (taskScoped : Prop) : Prop :=
  role = .primary ∧ taskScoped

def verified (role : Role) (finding : Finding) (sameRevision observed : Prop) : Prop :=
  role = .primary ∧ finding = .proved ∧ sameRevision ∧ observed

def mayQueue (ownerAllows validRequest : Prop) : Prop := ownerAllows ∧ validRequest

def mayDispatch (ownerAllows validRequest benchIdle : Prop) : Prop :=
  mayQueue ownerAllows validRequest ∧ benchIdle

theorem ordinaryWorkWithMissingProof (ownerAllows nativeAllows : Prop)
    (owner : ownerAllows) (native : nativeAllows) :
    ordinaryWork ownerAllows nativeAllows ∧ ¬ verified .primary .missing True True := by
  refine ⟨⟨owner, native⟩, ?_⟩
  intro evidence
  cases evidence.2.1

theorem nativePermissionPreserved (ownerAllows nativeAllows : Prop)
    (allowed : ordinaryWork ownerAllows nativeAllows) : nativeAllows := allowed.2

theorem delegationRequiresPrimary (role : Role) (taskScoped : Prop)
    (delegation : mayDelegate role taskScoped) : role = .primary := delegation.1

theorem verificationRequiresSameRevision (role : Role) (finding : Finding)
    (sameRevision observed : Prop) (evidence : verified role finding sameRevision observed) :
    sameRevision := evidence.2.2.1

theorem authorizedRequestsQueueWhileBusy (ownerAllows validRequest benchIdle : Prop)
    (owner : ownerAllows) (request : validRequest) (busy : ¬ benchIdle) :
    mayQueue ownerAllows validRequest ∧ ¬ mayDispatch ownerAllows validRequest benchIdle :=
  ⟨⟨owner, request⟩, fun dispatch => busy dispatch.2⟩

-- Branch classification and owner consent are inputs from outside this model.
inductive Destination where
  | development | delivery

def required (destinations : List Destination) : Prop :=
  Destination.delivery ∈ destinations

def transfer (destinations : List Destination) (authorized nativeAllowed evidence : Prop) : Prop :=
  authorized ∧ nativeAllowed ∧ (required destinations → evidence)

theorem developmentWithoutEvidence (authorized nativeAllowed : Prop)
    (owner : authorized) (prior : nativeAllowed) :
    transfer [.development] authorized nativeAllowed False := by
  refine ⟨owner, prior, ?_⟩
  intro strict
  cases strict with
  | tail _ impossible => cases impossible

theorem mixedTransferRequiresEvidence (destinations : List Destination)
    (authorized nativeAllowed evidence : Prop)
    (approved : transfer (.development :: destinations) authorized nativeAllowed evidence)
    (strict : required destinations) : evidence :=
  approved.2.2 (List.mem_cons_of_mem _ strict)

def recoverablePair (sameDestination gitConfirmed doltConfirmed : Prop) : Prop :=
  sameDestination ∧ gitConfirmed ∧ doltConfirmed

theorem pairRequiresBoth (destination git dolt : Prop)
    (receipt : recoverablePair destination git dolt) : git ∧ dolt := receipt.2

def eligible (minimum : Nat) (exclusiveLimit : Option Nat) (release : Nat) : Prop :=
  minimum ≤ release ∧ ∀ upper, exclusiveLimit = some upper → release < upper

theorem openRangePreservesLater (minimum release later : Nat)
    (current : eligible minimum none release) (newer : release ≤ later) :
    eligible minimum none later :=
  ⟨Nat.le_trans current.1 newer, fun _ impossible => nomatch impossible⟩

theorem matchingRangeCannotProveObservation (minimum release : Nat)
    (matchVersion : eligible minimum none release) :
    eligible minimum none release ∧ ¬ verified .primary .proved True False :=
  ⟨matchVersion, fun evidence => evidence.2.2.2⟩

end AdvisoryWorkflow

#print axioms AdvisoryWorkflow.ordinaryWorkWithMissingProof
#print axioms AdvisoryWorkflow.nativePermissionPreserved
#print axioms AdvisoryWorkflow.delegationRequiresPrimary
#print axioms AdvisoryWorkflow.verificationRequiresSameRevision
#print axioms AdvisoryWorkflow.authorizedRequestsQueueWhileBusy
#print axioms AdvisoryWorkflow.developmentWithoutEvidence
#print axioms AdvisoryWorkflow.mixedTransferRequiresEvidence
#print axioms AdvisoryWorkflow.pairRequiresBoth
#print axioms AdvisoryWorkflow.openRangePreservesLater
#print axioms AdvisoryWorkflow.matchingRangeCannotProveObservation
