def admit (pinned clean approved : Bool) := pinned && clean && approved
def deliver (bound fresh prompt : Bool) := bound && fresh && prompt
theorem noPromotion (a b : Bool) : admit a b false = false := by simp [admit]
theorem stale (a b : Bool) : admit a false b = false := by simp [admit]
theorem noReceipt (a b : Bool) : deliver a b false = false := by simp [deliver]
example : admit true true true = true := rfl
example : deliver true true true = true := rfl
