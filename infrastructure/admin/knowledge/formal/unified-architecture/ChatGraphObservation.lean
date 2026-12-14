namespace ChatGraphObservation

def contextBeforeWork (sameTurn complete pinned : Prop) (contextAt firstWorkAt : Nat) : Prop :=
  sameTurn ∧ complete ∧ pinned ∧ contextAt < firstWorkAt

def resultAfterWork (sameTurn graphRows : Prop) (lastWorkAt resultAt : Nat) : Prop :=
  sameTurn ∧ graphRows ∧ lastWorkAt < resultAt

def ordinaryWork (clientAllows _monitorAvailable : Prop) : Prop :=
  clientAllows

def finishTurn (_monitorAvailable _hasResult : Prop) : Prop :=
  True

def autoContext (verifiedBinding publishedGraph inPrompt : Prop) : Prop :=
  verifiedBinding ∧ publishedGraph ∧ inPrompt

theorem scopedGraphCyclePossibleWithoutFormalPlan :
    contextBeforeWork True True True 0 1 ∧ resultAfterWork True True 2 3 := by
  exact ⟨⟨True.intro, True.intro, True.intro, by decide⟩, ⟨True.intro, True.intro, by decide⟩⟩

theorem foreignContextDoesNotCount (complete pinned : Prop) (contextAt firstWorkAt : Nat) :
    ¬ contextBeforeWork False complete pinned contextAt firstWorkAt :=
  fun audit => audit.1

theorem laterWorkNeedsAnotherResult (sameTurn graphRows : Prop) (lastWorkAt resultAt : Nat)
    (later : resultAt ≤ lastWorkAt) : ¬ resultAfterWork sameTurn graphRows lastWorkAt resultAt :=
  fun audit => Nat.not_lt_of_ge later audit.2.2

theorem outagePreservesOrdinaryWorkAndStop (clientAllows : Prop) (allowed : clientAllows) :
    ordinaryWork clientAllows False ∧ finishTurn False False :=
  ⟨allowed, True.intro⟩

theorem automaticContextRequiresBinding (publishedGraph inPrompt : Prop) :
    ¬ autoContext False publishedGraph inPrompt :=
  fun evidence => evidence.1

theorem automaticContextAndOrdinaryWorkWithoutMonitor :
    autoContext True True True ∧ contextBeforeWork True True True 0 1 ∧ ordinaryWork True False := by
  exact ⟨⟨True.intro, True.intro, True.intro⟩, ⟨True.intro, True.intro, True.intro, by decide⟩, True.intro⟩

theorem missingPublicationPreservesWorkAndStop (clientAllows : Prop) (allowed : clientAllows) :
    ¬ autoContext True False True ∧ ordinaryWork clientAllows True ∧ finishTurn True False :=
  ⟨(fun evidence => evidence.2.1), allowed, True.intro⟩

def attributedSave (timely inserted readback : Prop) := timely ∧ inserted ∧ readback

theorem cannotBorrowWrite (timely readback : Prop) :
    ¬ attributedSave timely False readback :=
  fun evidence => evidence.2.1

theorem writeThenConfirm : attributedSave True True True :=
  ⟨True.intro, True.intro, True.intro⟩

end ChatGraphObservation

#print axioms ChatGraphObservation.scopedGraphCyclePossibleWithoutFormalPlan
#print axioms ChatGraphObservation.foreignContextDoesNotCount
#print axioms ChatGraphObservation.laterWorkNeedsAnotherResult
#print axioms ChatGraphObservation.outagePreservesOrdinaryWorkAndStop
#print axioms ChatGraphObservation.automaticContextRequiresBinding
#print axioms ChatGraphObservation.automaticContextAndOrdinaryWorkWithoutMonitor
#print axioms ChatGraphObservation.missingPublicationPreservesWorkAndStop
#print axioms ChatGraphObservation.cannotBorrowWrite
#print axioms ChatGraphObservation.writeThenConfirm
