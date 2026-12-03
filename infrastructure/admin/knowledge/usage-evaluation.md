# Comparable task usage

Tags: токены, аудит

`context_benchmark.py compare baseline.json candidate.json --output ../local/comparison.json`
compares recorded provider usage without launching models. Version 2 manifests require:

- `task`, `models`, `efforts`, `elapsedSeconds`, and all root/child `sessions` with metric paths.
- `taskFiles`, `conditionFiles`, `resultFiles`: nonempty inventories of `{id,path,sha256}`.
  Paths are relative to each manifest. IDs and hashes define identity; path spelling does not.
- `datasetSha256`: `inventory_digest()` of sorted verified task input IDs/hashes.
- `criteriaFile`: fixed evaluation criteria; `qualityFile`: recorded structured check evidence.
- `usagePolicy`: explicit `provider`, observed client `environment` and `cachePolicy`.
- `qualityPassed`, `qualityEvidence`, `coverageComplete` declarations. These are necessary
  operator statements, not sufficient proof by themselves.

Quality evidence has `version:1`, `task`, `datasetSha256`, `criteriaSha256`, `checker`,
`runSha256`, and nonempty `checks` with unique IDs, `passed` booleans and evidence strings.
`runSha256` is computed by `run_identity(manifest_path, manifest)` over verified condition,
output and session-metric artifacts. Reusing baseline quality for a different candidate fails.
The program reads actual files, validates supplied hashes and binds evidence to those bytes.
Check IDs, criteria, checker, model/effort and usage protocol must agree across conditions;
conditions and outputs may differ, but each must have its own quality evidence.

Metrics must identify provider and sessions/turns, be complete and include actual token totals.
The observed `source.environment` or `source.cliVersion` must match the declared environment.
This release supports controlled `cachePolicy:fresh-session` comparisons only, requiring
observed `usage.cached_input_tokens:0` in every metric. Unknown cache/client data or warmed
cache conditions prevent comparable savings; a declared policy cannot override observations.
Keep input/output/child/retry costs, and never count a whole session alongside its included turns.

Legacy manifests may be inspected but cannot establish comparable savings. Proxy tokenizer counts,
character counts, faster searches or a smaller packet with lost evidence are not whole-task savings.
The program verifies recorded consistency, not authenticity: a dishonest collector/checker can
forge files. It does not independently prove that undeclared children/retries never existed or that
a claimed passing quality check was executed. Preserve original provider exports and checker outputs;
report these limitations instead of treating local hashes as authority or causal proof.
