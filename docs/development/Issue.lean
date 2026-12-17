def closeIssue (recorded synthetic field same : Bool) := recorded && synthetic && field && same
theorem needsBoth (r s f p : Bool) (h : closeIssue r s f p = true) : s = true ∧ f = true := by
  simp [closeIssue] at h
  exact ⟨h.1.1.2, h.1.2⟩
example : closeIssue true true true true = true := rfl
example : closeIssue true true false true = false := rfl
example : closeIssue true true true false = false := rfl
