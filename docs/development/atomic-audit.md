# Assertion-level audit of AGPK

The baseline at 686839b records 1,245 passing method IDs after partitioning
111 redundant impact traversals and two repeated scalar examples. The same
cycle and the approved media and version examples still run. Use 80ef6ce
to replay the original blind experiments. Their results apply to those bytes.

test-lineage.json maps eight large methods to 53 narrower methods, including
new fixtures for graph revisions and journal-only reads. 1,237 IDs remain
stable. The only assertion removed in this split compares a pair among
five digests already required to be distinct. Replaying a write to detect
an idempotence failure is deliberate. The 1,290 methods at that revision include 248
single-site methods. Stateful scenario methods may remain multi-site.
After ad6678d, 37 tuple equalities in 19 modules were split into
individual field checks. Expanding the previous tuple expressions
pairwise gives the same multiset of 4,853 assertions by test ID.
This comparison is syntactic. The passing independent run checks the
actual evaluation on the fixture inputs.

## Read a fact

oracle-links.jsonl contains one row per test, then a dictionary of module
SHA-256 values and predicate rules. Each fact is [module, line, UTF-8 byte
column, rule, Python expression]. Resolve module under infrastructure/admin/tools/tests.
The rule gives the formal predicate and one symbolic violation. Arguments
a and b refer to the first two positional operands after expansion.
For raises, inspect the associated block or callable. For a mock, use
the call history at the indicated site. The ID and exact fixture supply
the scenario. Repeated visits have separate occurrence numbers in the runner.
Route is an inherited review hint only. Controls refer to historical
assertion-cases, not evidence reissued on this commit.

Oracle.lean proves only that accepted and rejected witnesses of a predicate
are distinct. It does not prove that a Python property follows from an owner
axiom. The runner challenges comparisons with changed scalar expectations,
distinct identities, missing exceptions, wrong call counts or synthetic
operands of the same comparison family. A rejection demonstrates sensitivity
of that comparison. No production mutation is implied. The branch for
arbitrary operands deliberately avoids calling application code again.

## Reproduce

Use Python 3.12 in an isolated local qualification environment. In the
suite-audit.md shard procedure set AGPK_ORACLE_AUDIT=1 for suite_run.py.
Use a fresh process per group. Run atomic_check.py separately. It must
see three distinct failures and no errors. Seal the shards as described
in suite-audit.md, then run atomic_report.py SHARD_ROOT. Compare against
atomic-result.json, allowing a new commit only after reviewing changes.
The report checks the exact source index, occurrence counts and matching
control counts. Treat the local trace directory as trusted. It is not a
signed attestation. Changes in test discovery require explicit mapping
or a reviewed new inventory. Do not regenerate historical receipts.

Atomic mode uses unittest subTest, separate from regular release execution.
One failed comparison need not hide later comparisons. An exception during
fixture creation or expression evaluation can still interrupt the scenario.
Repeated loop visits and compound expressions do not prove distinct behavior.
Use only disposable fixtures because subtests may continue after failure.
No hook is installed. The default qualification run remains uninstrumented.

## Integrity of worker output

Every atomic worker checks its source scope before and after execution.
Its result includes the revision and SHA-256 of the site, count and control
streams. The coordinator verifies the worker hash and consumes the same bytes
it checked. Existing unbound runs must be replayed from clean sources.
No historical result acquires this evidence through resealing.

Run python -B docs/development/trace_check.py for the receipt controls.
Before the fix, adding nine to both counts of the first site in shard u00
on a copy of the b85ad4b run changed the accepted total to 10,038.
The same operation on a disposable copy of the f4df978 run fails at
the worker receipt. This covers accidental corruption after worker exit.
An actor able to rewrite the entire manifest and all associated evidence
is outside this trust model. A matching start and end commit also cannot
detect a transient change reverted during execution.

## Pre-release review at 512a644

Run necessity.py docs/development/oracle-links.jsonl from the repository root.
The input is the registry rebuilt from the nine workers, checked by atomic_report.
Every one of the 1,292 methods resolved to a definition and at least one executed
assertion. There were 4,860 locations and 10,036 observed comparisons. Only 249
methods had one location. A scenario may still test several independent properties.
The 170 repeated expressions in 150 methods merit review on future edits.

* Split four combined predicates in Dolt ancestry and search. No direct literal
  truth checks, self-equalities or top-level conjunctions remain in the traced
  assertions. More complex helpers and compound collection checks remain possible.
* No identical method bodies. Five groups agree after replacing literals.
  They vary SQL contract violations, rejection state, English and Russian
  normalization, word boundaries or deferred cleanup. Retain the input distinctions.
* Seventeen groups share assertion text. Shared exception guards do not identify
  the same action. Examples include history at admission versus observation,
  edited graph pins at different read boundaries, lock owners versus age, and
  signed plans with and without isolation. Do not deduplicate by guard spelling.
* The two widening scenarios share checks for stale expectations and new samples.
  Changing previous is caught by only one. Keep both historical blind trials
  reproducible. The three impact traversals still have zero repeated inputs
  between the observation group and the other two.
* suite_matrix tested 53 design methods against 30 changes and 29 generator
  methods against 15 changes. All 45 changes caused at least one assertion
  failure. Four design and twelve generator changes had exactly one detecting
  method. Individual errors are inconclusive. suite_omissions detected eight
  omissions. These experiments do not establish necessity of every other method.
* The two new methods exercise distinct risks. One tests two tips with an
  unavailable journal, the other delivers to a real local bare main and checks
  both warning and remote SHA. Explicit verify remains strict. Pending telemetry
  is checked separately in the identity tests.

Review of the migration changes used the same source and diff digest for two
local critics. Both identified loss of alternative source names in the diagnostic.
Count destination paths and report every matching managed source. The previous
algorithm still detected the alias. The journal is included through Layout.repos.
Uncertain file identity matters for relocation and is independent of Git delivery.
The installation trials cover identical session IDs in a real CLI with a local
fixture response provider. Desktop attachment and trust remain client decisions.

## Independent identity controls for candidate d7bd3b9

The packaged workspace enrolled the kit itself, read the pinned feature,
saved an assignment, ran the researcher, Lean, developer and critic, ended
the task twice and checked product, journal and Dolt pins on a disposable
project. Review run 793221016f7f4696a332377ebecd3f2d has receipt SHA-256
64dd639be5fdd1681b36f6b1bbc0206b76e18fe13805a265aec7cf914500df70.
The first two proof attempts did not pass. The lead supplied a conjunction
proof for the final run. The proof distinguishes joint premises from a
repeated premise and assumes accurate file observations.

The critic returned ready. Running the proposal separately on Windows
exposed literal slash expectations. The lead rejected that proposal as
written. Keep the existing real alias test with native paths. Supplement
it with two independent synthetic key controls, one per component.
Run python -B docs/development/isolation_check.py and then
python -B docs/development/alias_faults.py. The former runs ten checks.
The latter requires the two new controls to pass on the full key and
reject only their own fault when either component is discarded.
These checks are separate from the 1,292 discovered methods. The package
code was unchanged. The d7bd3b9 worker-bound run reproduced all 4,860
assertion locations and 10,036 occurrences with zero skipped methods.

## Integrated package controls at 65a56c3

Both package profiles run release_controls.py. The package probes load the
extracted modules, then the audit probes exercise the source runner. The
receipt records 35 methods in four suites and separate fault counts. Missing
or mismatched evidence invalidates qualification. This does not affect Git
transport. The full trace audit found 10,045 visits to 4,860 assertion sites
in 1,292 methods. The nine additional visits come from three more incomplete
package records, each exercising three guards. An unrelated Git error can no
longer satisfy the negative control for a changed working tree.
