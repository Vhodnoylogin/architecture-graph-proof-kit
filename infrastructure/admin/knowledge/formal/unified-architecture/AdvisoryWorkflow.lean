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

end AdvisoryWorkflow

#print axioms AdvisoryWorkflow.ordinaryWorkWithMissingProof
#print axioms AdvisoryWorkflow.nativePermissionPreserved
#print axioms AdvisoryWorkflow.delegationRequiresPrimary
#print axioms AdvisoryWorkflow.verificationRequiresSameRevision
#print axioms AdvisoryWorkflow.authorizedRequestsQueueWhileBusy
