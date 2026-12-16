-- Assume complete enumeration of the managed regular files on stable filesystems.
-- Identity includes the volume. Both alias counts are accurate throughout the scan.
structure Entry where
  volume : Nat
  file : Nat
  links : Nat
  deriving DecidableEq

def relevant (e : Entry) := e.links > 1
def conflict (a b : Entry) := relevant a ∧ relevant b ∧ a.volume = b.volume ∧ a.file = b.file

theorem detects (a b : Entry) (ha : 1 < a.links) (hb : 1 < b.links)
    (v : a.volume = b.volume) (f : a.file = b.file) : conflict a b :=
  ⟨ha, hb, v, f⟩

theorem unrelated (a b : Entry) (d : a.volume ≠ b.volume ∨ a.file ≠ b.file) :
    ¬ conflict a b := fun c => d.elim (fun v => v c.2.2.1) (fun f => f c.2.2.2)

example : conflict ⟨1,9,2⟩ ⟨1,9,2⟩ := by constructor <;> simp [relevant]
example : ¬ conflict ⟨1,9,2⟩ ⟨2,9,2⟩ := by simp [conflict]
