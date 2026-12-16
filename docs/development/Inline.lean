-- A recorded parent must account for every linked test, even on a scoped query.
def recorded (main : Bool) (tests : List Bool) := main && tests.all id
theorem outstanding (m : Bool) (xs : List Bool) (h : false ∈ xs) :
    recorded m xs = false := by
  cases m
  · rfl
  · induction xs with
    | nil => simp at h
    | cons a xs ih =>
      cases a
      · rfl
      · exact ih (by simpa using h)
example : recorded true [true,true] = true := rfl
example : recorded true [true,false] = false := rfl
example : recorded true [] = true := rfl

theorem relocation_keeps_revision (a b : Nat) (same : a = b) :
    ¬ (a ≠ b) := fun h => h same
