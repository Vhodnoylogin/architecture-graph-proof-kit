# Independent experiment on AGPK test design

Owner goal: derive tests from justified contracts before implementation. Preserve
the goal across technical revisions. Reconsider it explicitly if the concept changes.
Scope: pure design APIs. No project writes. Evidence requires decisive justified
outcomes. Unknown is distinct from false. No claim about the whole toolkit.

* signed-axis: for x,y independent, x implies permission and !x implies refusal.
  Require all four assignments, exactly both x crossings, no y crossing. Permuting
  axes preserves the relation. Also check chained implications.
* ambiguity: removing a conclusion, adding contradictory support or circular
  support alone must leave no usable vectors. No invented premises.
* integer-crossings: closed [-9,9], [5,5], negative and exact JSON extrema.
  Check endpoints and neighbours, both transitions, no duplicate inputs.
  Midpoint 0 is an additional representative for analysis, outside the required
  neighbour set. Reject inverted, Boolean and unsafe bounds.
* observation: rejection requires identical bytes. Missing observations cannot
  pass. Check both acceptance mismatches and missing Boolean verdict.
* revision: widen [1,3] to [1,4]. 4 changes verdict and 5 is new. Preserve parent.

Freeze before authoring. Writer gets this specification and API only.
Compare against unchanged baseline on the same injected faults. Separate
assertion failures from errors. Preserve the original suite on any coverage gap.
