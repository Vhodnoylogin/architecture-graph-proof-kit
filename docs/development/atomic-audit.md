# Assertion-level audit of AGPK

The baseline at 686839b records 1,245 passing method IDs after partitioning
111 redundant impact traversals and two repeated scalar examples. The same
cycle and the approved media and version examples still run. Use 80ef6ce
to replay the original blind experiments. Their results apply to those bytes.

test-lineage.json maps eight large methods to 53 narrower methods, including
new fixtures for graph revisions and journal-only reads. 1,237 IDs remain
stable. The only assertion removed in this split compares a pair among
five digests already required to be distinct. Replaying a write to detect
an idempotence failure is deliberate. The 1,290 current methods include 248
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
