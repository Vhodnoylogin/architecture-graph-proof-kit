structure Reply where
  taskMatches : Bool
  snapshotMatches : Bool
  valid : Bool
  humanLabel : Bool

def recordable (r : Reply) := r.taskMatches && r.snapshotMatches && r.valid
def authorityAfterReply (prior : Bool) (_ : Reply) := prior

theorem sameScope (r : Reply) (h : recordable r = true) :
    r.taskMatches = true ∧ r.snapshotMatches = true := by
  simp [recordable] at h
  grind
theorem noGrant (r : Reply) : authorityAfterReply false r = false := rfl
example : recordable ⟨true,true,true,true⟩ = true := by decide
example : recordable ⟨true,false,true,true⟩ = false := by decide
