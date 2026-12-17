structure RunGate where
  adopted : Bool
  optedIn : Bool
  planned : Bool
  qualified : Bool
  fresh : Bool
  exited : Bool
  answered : Bool

def launch (r : RunGate) := r.adopted && r.optedIn && r.planned && r.qualified && r.fresh
def returned (r : RunGate) := launch r && r.exited && r.answered

theorem resultRequiresAnswer (r : RunGate) (h : returned r = true) :
    r.answered = true ∧ r.exited = true ∧ r.optedIn = true ∧ r.planned = true ∧ r.fresh = true := by
  simp [returned, launch] at h
  grind

example : returned ⟨true,true,true,true,true,true,true⟩ = true := by decide
example : returned ⟨true,true,true,true,true,true,false⟩ = false := by decide
example : launch ⟨true,true,true,true,false,true,true⟩ = false := by decide
