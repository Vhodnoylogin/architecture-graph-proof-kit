-- Scope: managed clients, with a shared lease during graph access.
def mayRead (registered journalMatches cwdMatches : Bool) :=
  registered && journalMatches && cwdMatches
theorem stale (registered cwd : Bool) : mayRead registered false cwd = false := by
  simp [mayRead]
example : mayRead true true true = true := rfl
example : mayRead true true false = false := rfl
example : mayRead false true true = false := rfl

-- One session projected from a validated map. None at the outer level means
-- omitted; some none explicitly removes this session. Epochs must be fresh.
structure Route where
  epoch : Nat
  subject : Option Nat

def install (old : Route) (overrideMap : Option (Option Nat)) (fresh : Nat) : Route :=
  ⟨fresh, overrideMap.getD old.subject⟩

def seen (r : Route) (epoch subject : Nat) : Prop :=
  r.epoch = epoch ∧ r.subject = some subject

theorem inherited (r : Route) (a b : Nat) :
    (install (install r none a) none b).subject = r.subject := rfl

theorem noReplay (r : Route) (m : Option (Option Nat)) (fresh s : Nat)
    (h : fresh ≠ r.epoch) : ¬ seen (install r m fresh) r.epoch s :=
  fun claim => h claim.left

example : seen (install ⟨1, some 7⟩ none 2) 2 7 := ⟨rfl, rfl⟩
example : (install ⟨1, some 7⟩ (some none) 2).subject ≠ some 7 := by decide
-- Counterexample for the former default of an explicit empty map.
example : (install ⟨1, some 7⟩ (some none) 2).subject ≠ (install ⟨1, some 7⟩ none 2).subject := by decide
