/- A read-only summary answers path queries at original entry and exit ports.
   Each exposed step must carry a path in the same underlying snapshot.
   The relation can represent one chosen edge type or an approved query policy. -/
namespace GraphView

inductive Path {V : Type} (edge : V → V → Prop) : V → V → Prop where
  | stay (a : V) : Path edge a a
  | next {a b c : V} : edge a b → Path edge b c → Path edge a c

theorem appendPath {V : Type} {edge : V → V → Prop} {a b c : V}
    (ab : Path edge a b) (bc : Path edge b c) : Path edge a c := by
  induction ab with
  | stay => exact bc
  | next first _ ih => exact .next first (ih bc)

theorem summaryPathsHaveWitnesses {V : Type} {edge summary : V → V → Prop}
    (expand : ∀ a b, summary a b → Path edge a b) {start finish : V}
    (shown : Path summary start finish) : Path edge start finish := by
  induction shown with
  | stay => exact .stay _
  | next link _ ih => exact appendPath (expand _ _ link) ih

theorem sameReachabilityAtPorts {V : Type} {edge summary : V → V → Prop}
    (expand : ∀ a b, summary a b → Path edge a b)
    (cover : ∀ a b, edge a b → Path summary a b) (start finish : V) :
    Path summary start finish ↔ Path edge start finish :=
  ⟨summaryPathsHaveWitnesses expand, summaryPathsHaveWitnesses cover⟩

/- Two unconnected details are grouped under the same label. -/
inductive Node where | source | input | output | consumer
inductive Original : Node → Node → Prop where
  | enter : Original .source .input
  | leave : Original .output .consumer

inductive Display where | source | group | consumer
inductive Folded : Display → Display → Prop where
  | enter : Folded .source .group
  | leave : Folded .group .consumer

theorem naiveFoldInventsPath :
    Path Folded .source .consumer ∧ ¬ Path Original .source .consumer := by
  constructor
  · exact .next .enter (.next .leave (.stay _))
  · intro alleged
    cases alleged with
    | next first rest =>
      cases first
      cases rest with
      | next impossible _ => cases impossible

#print axioms summaryPathsHaveWitnesses
#print axioms sameReachabilityAtPorts
#print axioms naiveFoldInventsPath

/- A reported path has a concrete list of original (source, type, target)
   triples. Each triple must be present, allowed and joined at its original
   endpoint. Display groups do not occur in this endpoint type. -/
structure Arc (V R : Type) where
  source : V
  relation : R
  target : V

inductive Witness {V R : Type} (original : Arc V R → Prop) (allowed : R → Prop) :
    V → V → List (Arc V R) → Prop where
  | stay (a : V) : Witness original allowed a a []
  | next (e : Arc V R) {finish tail} : original e → allowed e.relation →
      Witness original allowed e.target finish tail →
      Witness original allowed e.source finish (e :: tail)

theorem typedPathIffOriginalWitness {V R : Type} (original : Arc V R → Prop) (allowed : R → Prop)
    (a b : V) : Path (fun u v => ∃ e, original e ∧ allowed e.relation ∧ e.source = u ∧ e.target = v) a b
      ↔ ∃ steps, Witness original allowed a b steps := by
  constructor
  · intro route
    induction route with
    | stay a => exact ⟨[], .stay a⟩
    | next first _ ih =>
      obtain ⟨e, actual, permitted, rfl, rfl⟩ := first
      obtain ⟨rest, witness⟩ := ih
      exact ⟨_, .next e actual permitted witness⟩
  · rintro ⟨_, witness⟩
    induction witness with
    | stay a => exact .stay a
    | next e actual permitted _ ih => exact .next ⟨e, actual, permitted, rfl, rfl⟩ ih

#print axioms typedPathIffOriginalWitness

/- A source is one registered physical journal or pinned product. The loader proves
   "recorded" using the generation's node origins. Source registration supplies
   its project membership even when a product has no graph fragments. -/
inductive Located (Fact Source : Type) where
  | project
  | source (s : Source)
  | fact (f : Fact)

inductive Membership {F S : Type} (recorded : F → S → Prop) :
    Located F S → Located F S → Prop where
  | recordedIn {f s} : recorded f s → Membership recorded (.fact f) (.source s)
  | sourceOf (s) : Membership recorded (.source s) .project

def Weak {V : Type} (edge : V → V → Prop) (a b : V) := edge a b ∨ edge b a

private theorem reverseWeakPath {V : Type} {edge : V → V → Prop} {a b : V}
    (p : Path (Weak edge) a b) : Path (Weak edge) b a := by
  induction p with
  | stay => exact .stay _
  | next first _ ih => exact appendPath ih (.next first.symm (.stay _))

theorem everyVertexReachesProject {F S : Type} {recorded : F → S → Prop}
    (covered : ∀ f, ∃ s, recorded f s) (v : Located F S) :
    Path (Membership recorded) v .project := by
  cases v with
  | project => exact .stay _
  | source s => exact .next (.sourceOf s) (.stay _)
  | fact f =>
    obtain ⟨s, physical⟩ := covered f
    exact .next (.recordedIn physical) (.next (.sourceOf s) (.stay _))

theorem projectStructurallyConnected {F S : Type} {recorded : F → S → Prop}
    (covered : ∀ f, ∃ s, recorded f s) (a b : Located F S) :
    Path (Weak (Membership recorded)) a b := by
  have root (v : Located F S) : Path (Weak (Membership recorded)) v .project :=
    summaryPathsHaveWitnesses (fun _ _ e => .next (.inl e) (.stay _))
      (everyVertexReachesProject covered v)
  exact appendPath (root a) (reverseWeakPath (root b))

/- Subject queries select only original facts and directed domain relations. -/
inductive SubjectStep {F S : Type} (subject : F → F → Prop) : Located F S → Located F S → Prop where
  | native {f g} : subject f g → SubjectStep subject (.fact f) (.fact g)

theorem membershipCannotServeAsSubjectStep {F S : Type} {recorded : F → S → Prop}
    (subject : F → F → Prop) {a b : Located F S} (link : Membership recorded a b) :
    ¬ SubjectStep subject a b := by
  cases link <;> intro purported <;> cases purported

/- Negative control. Even with a registered source, an unrecorded isolated fact
   cannot leave its vertex. Provenance coverage is a necessary input. -/
theorem uncoveredFactCannotReachProject :
    ¬ Path (Weak (Membership (fun (_ : Unit) (_ : Unit) => False))) (.fact ()) .project := by
  intro path
  cases path with
  | next first _ =>
    cases first with
    | inl outgoing => cases outgoing with | recordedIn absent => exact absent
    | inr incoming => cases incoming

#print axioms everyVertexReachesProject
#print axioms projectStructurallyConnected
#print axioms membershipCannotServeAsSubjectStep
#print axioms uncoveredFactCannotReachProject

end GraphView
