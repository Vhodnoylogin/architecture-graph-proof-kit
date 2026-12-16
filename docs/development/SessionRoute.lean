-- Scope: managed clients, with a shared lease during graph access.
def mayRead (registered journalMatches cwdMatches : Bool) :=
  registered && journalMatches && cwdMatches
theorem stale (registered cwd : Bool) : mayRead registered false cwd = false := by
  simp [mayRead]
example : mayRead true true true = true := rfl
example : mayRead true true false = false := rfl
example : mayRead false true true = false := rfl
