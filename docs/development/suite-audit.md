# Review of the AGPK test inventory

The population is the 1,245 Python unittest IDs qualified at f0db574. The
instrumented run at df47915 includes the first eight repairs. Later focused
repairs are listed separately. No test IDs were removed. A test method may
contain many examples. These numbers do not include the separate release stages.

## Read the results

* suite-inventory.jsonl contains one line per ID and a final summary record.
  The line number, directly named checks, checks observed in unittest.case,
  infrastructure files and counts describe that exact run. A route is a
  suggested requirement for review based on module purpose. Only controls
  reference existing explicit assertion-case links. Neither implies acceptance.
* Exclusive lines are lines seen under just that ID, including setup and
  teardown. Child processes, copied code, other languages, external fixtures
  and uninstrumented code are outside the probe. Concurrent work can affect
  attribution. Compare equivalent inputs and outputs before reducing tests.
  TestAudit.lean proves a set inclusion rule and gives a counterexample to
  inferring equivalence from one kind of observation. It does not prove
  the Python implementation or the meaning of any test.
* suite-matrix.json retains failing and uncertain method IDs per family.
  Keys for the generator are zero-based indices in campaign_holdout.controls.
  An assertion failure is a screening signal. A crash or skip is uncertain.
  A pass can mean the changed behavior was outside the test's purpose.
* suite-controls.json records the pinned assertion classifications from
  unittest_evidence, including the evidence digest. This narrower measurement
  checks the assertion site and distinguishes dependence on diagnostic wording.
  Raw logs stay local.

## Disposition

1. Eight omission checks in suite_omissions passed on both valid and corrupt
   outputs before repair. Test inputs lost two historical facts, six references
   (with a consistent count), both references at zero limit, five public
   judgments, two controls in each of two tests, two candidate versions and
   seven unselected stages respectively. Require the expected records before
   inspecting their properties. The checks now fail on these omissions.
2. The descriptor test intercepted read_text but a second read_bytes passed.
   Count descriptor opens through pathlib during enabled(). The independent
   pins test accepted a no-op scope function. Check the result and change
   one dependency at a time. Both control faults must now be caught.
3. The impact observation test repeats 111 identical check_impact calls
   already made by domain and integrity (102 features and 9 requirements).
   It also exercises a distinct cyclic graph. Keep the frozen writer file
   for the historical replay in campaign_controls.py. For a new campaign
   factor out only the repeated traversal. The typical version and media
   checks repeat individual examples but also check model traces.
4. test_widening_revises_expectations is subsumed by test_widen on the
   two observed revision fields for [1,3] becoming [1,4]. The earlier test
   also checks previous and unchanged input. The fixtures differ in the
   reference digest and represent separate blind trial cohorts. Keep both
   for reproduction. A future combined suite can parameterize the digest.
5. FixtureCleanupTest tests a helper defined inside the tests themselves.
   Keep it in infrastructure assurance and exclude it from product claims.
   Mock call assertions and subprocess checks can be meaningful even with
   no unittest.case events. Investigate the layout child under optimized
   Python separately since its inline assert statements can be disabled.
6. Among the same-line groups, the contract correspondence cases distinguish
   SMT outcomes, the Boolean cases distinguish signed axes and equality,
   and the interval cases distinguish extremes, typical values and exhaustive
   small ranges. The query boundary pair inspects identifiers versus lexical
   tokens. The upgrade pair distinguishes diagnostics from behavior. Other
   groups include recovery at different crash points, replay versus first
   writes, wrong destination versus wrong ancestry, concurrent reads versus
   schema failure, modified manifest versus dirty inputs, and distinct
   authorization paths. Line overlap alone cannot justify deletion.

## Reproduce locally

Use a clean trusted checkout at df47915 for the full inventory and the
audit scripts from this revision. Use the isolated release unit environment
with its local Git configuration, Dolt, SMT and Hyperon bindings. Record
unittest discovery as discovery.json with commit and ids. For each disjoint
group of modules run python -B suite_run.py FOLDER/u00 MODULE ... in a fresh
process with its own scratch and host state, changing the shard name each
time. Run suite_run.py FOLDER to seal the ID inventory, then
suite_audit.py FOLDER BASELINE_DISCOVERY_JSON and capture UTF-8 stdout.
This is a local analysis helper for trusted traces, not release attestation.
Use the release runner for qualification.

From the checkout root run python -B docs/development/suite_matrix.py,
suite_omissions.py and suite_overlap.py separately. Use the native
infrastructure/deploy/tools/unittest_evidence.py with the tracked
infrastructure/admin/knowledge/assertion-cases.json, exact commit, absolute
output outside the checkout and a local Lean binding. Do not compare the
raw log digest across machines. For pre-repair replay use the original test
sources and inspect each trial separately. The omission runner exits on
the first surviving fault.

## Results

The complete seven-shard run at df47915 passed 1,245 of 1,245 in 131
modules with zero skips. 714 methods reached at least one exclusive line.
72 methods formed 32 nonempty same-line groups. There were no identical
method bodies and two pairs matched after literal masking. 14 methods
had no directly named assert helper. 13 lacked a traced target (subprocess,
file or fixture tests). No whole method was established as disposable.

45 design methods ran against 30 faults and 29 generator methods against
15 faults. Each fault produced at least one failure. 19 method/fault pairs
were inconclusive. Three additional controls distinguished previously
unrewarded checks of mixed verdicts, integer decisions and wording-dependent
error codes. These are selected examples, not suite-wide mutation coverage.
The native 15 controls produced 12 behavioral detections, two diagnostic
detections and one surviving change with a second root guard still active.

To reproduce suite-inventory.jsonl use the df47915 test sources. The next
two fixes in test_contracts and test_projected_dependencies are intentionally
outside this measured baseline. The corresponding new suite_overlap.py
outputs must be detected for descriptor and scope. The widening failure
pairs are both, both and earlier-only for stale, new and previous fields.
The repeat counts are 102, 10, 112, 111 shared and 1 additional.

## Candidate 368ef1c

The fresh line probe on all 1,292 passing methods found 728 with at least
one exclusive line, 92 in 39 equal nonempty footprint groups, and 13 with
no observed in-process target. The latter include subprocess and file
checks, and a fixture helper. These observations include preparation and
cleanup. They cannot distinguish what a test asserts about a shared path.
See impact-368ef1c.json for the groups.

All five literal-masked body groups were challenged with one targeted
change per member in cohort_controls.py. All 13 changes failed only the
intended test in its group. The comparison covers distinct interval
decisions and state, Dolt contract guards, tag normalization and alias
boundaries, immediate versus deferred cleanup. The last two changes affect
reported results and diagnostics, not actual data deletion. This establishes
a distinction within each group. Other tests outside the group might also
detect those changes.

Run python -B docs/development/cohort_controls.py at the source root.
For new line probes run the shard procedure above without AGPK_ORACLE_AUDIT,
then python -B docs/development/suite_audit.py --current FOLDER. Each worker
records its revision and the digest of the measured line stream. Keep the
discovery manifest and all workers together. The frozen 1,245-method mode
remains available on its original revision. Run from clean trusted sources.
