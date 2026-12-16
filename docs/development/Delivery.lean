-- Evidence describes the exact tip. Publication also requires a working
-- transport, matching identity and any independent repository hooks.
def allowed (transport : Bool) (_evidence : Bool) := transport
def verified (evidence : Bool) := evidence

theorem independent (ready a b : Bool) : allowed ready a = allowed ready b := rfl
theorem noFalseReceipt : verified false = false := rfl
example : allowed true false = true := rfl
example : allowed false true = false := rfl
example : (true && false) ≠ allowed true false := by decide
