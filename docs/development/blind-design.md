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
* observation: rejection requires identical bytes. Missing rejection observations cannot
  pass. Check both acceptance mismatches and missing Boolean verdict.
* revision: widen [1,3] to [1,4]. 4 changes verdict and 5 is new. Preserve parent.

Freeze before authoring. Writer gets this specification and API only.
Compare against unchanged baseline on the same injected faults. Separate
assertion failures from errors. Preserve the original suite on any coverage gap.

## Results and limits

The specification and Lean file were frozen at 1a657a5, the first controls at
81eabe6, the blind tests at dcc4808. The writer received the API and contract
only. The coordinator read implementation code before choosing mutations.
This is a manual handoff, not automatic enforcement by AGPK.

Run python -B docs/development/blind_controls.py from repository root.
Each fault changes one module in a separate interpreter. Counts below use
assertion failures, not crashes or skips. The script prints tests, failures,
errors and skips. It reports survivors without treating them as product bugs.
To reproduce the initial comparison run the script from 4add7cd on that revision.

| Suite | Frozen 13 | Exploratory 6 | Misses |
| --- | --- | --- | --- |
| Existing two modules (25) | 13 | 5 | hide-unused-axis |
| Blind (6) | 13 | 2 | lost-freshness, invert-vectors, no-source-hash, no-rejection-guard |
| Strengthened (7) | 13 | 4 | lost-freshness, no-source-hash |

The second series was chosen after inspecting coverage. It is not a holdout.
These results do not establish how earlier authors worked or general superiority.
Retain both suites. Review formation of the design scope before delegation.
Require explicit source integrity, version changes during proof, observation
at export, and policies for invalid configurations as separate obligations.
Compare full observations rather than presence of a vector. Use different
contracts for pure logic, persistence, concurrency and generated code.

## Workflow audit

requirement_analysis.replay accepts signed rules manually extracted by a lead.
It computes a fixed point and distinguishes hypotheses from adopted facts.
This does not prove completeness of prompt extraction or arbitrary program
reachability. Preserve owner goals as versioned roots with explicit supersession
and reasons. Recheck affected conclusions. This remains a design requirement.

test_design.project links assignments, contracts, cases and crossings.
test_interval.points enumerates neighbours. The midpoint lemma proves membership,
not frequency or business importance. Choose typical samples from observed use
or a labelled sampling assumption. Derive transitions from a domain, constraints
and a definition of adjacency. Record environmental assumptions separately.
test_design.export offers an integer proposal and Boolean vectors. Neither
proves independent authorship or verifies a running application. Require the
writer to receive a frozen contract, public API and fixture requirements only.
Preserve a separate reviewer for comparison with prior evidence.

Two independent reviewers repeated the strengthened results at c19bd43.
The Lean signedCases statement covers support polarity only. Axis independence
is tested experimentally. Review also found that converting only y into 0/1
passed both Boolean suites. The writer supplied strict type checks. The int-y
control is reported separately from the original 19. Federation testing caught
a missing product node in this experiment's fragment. Restore the declaration
and verify actual graph assembly in addition to the pure design obligations.
