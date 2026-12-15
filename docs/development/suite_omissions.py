"""Run one omission per isolated unittest. Errors are not detections."""
import sys
import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd() / 'infrastructure/admin/tools/tests'))
CASES = [
    ('test_workspace_lifecycle.WorkspaceTest.test_proof_protects_indirect_evidence', 'release_view', 'facts'),
    ('test_context.ContextTests.test_markdown_parsed_once_for_many_candidates_and_diversity_skips_bodies', 'context_packet.build', 'references'),
    ('test_context.ContextTests.test_zero_limit_does_not_parse_bodies_but_keeps_source_checks', 'context_packet.build', 'references'),
    ('test_product_architecture.ProductArchitectureTests.test_topology_is_public_and_trace_exposes_actual_proof_premises', 'architecture.validate', 'judgments'),
    ('test_product_test_efficacy.TestEfficacy.test_other_failure_does_not_satisfy_a_negative_control', 'efficacy.run', 'controls'),
    ('test_product_test_efficacy.TestEfficacy.test_process_exit_zero_before_the_final_assertion_is_not_a_pass', 'efficacy.run', 'controls'),
    ('test_projected_dependencies.ProjectedDependencies.test_federated_manifest_preserves_both_version_references', 'graph.compatibility_report', 'candidates'),
    ('test_release_verify.LocalReleaseVerificationTests.test_reports_missing_runtime_and_unselected_stages_without_qualification', 'tool.qualify', 'results'),
]


def trial(name, target, field):
    module, cls, method = name.split('.')
    owner = import_module(module)
    case = getattr(owner, cls)
    *path, fn = target.split('.')
    for part in path:
        owner = getattr(owner, part)
    original = getattr(owner, fn)
    counts = []

    def omit(*args, **kwargs):
        value = original(*args, **kwargs)
        row = value[1] if field == 'controls' else value[0] if field in ('facts', 'candidates') else value
        if field == 'results':
            row = args[0]
        keep = int(field == 'results')
        counts.append(len(row[field]) - keep)
        row[field] = row[field][:keep]
        if field == 'references':
            row['retrieval']['referencedCount'] = 0
        return value

    clean = case(method).run()
    if not clean.wasSuccessful() or clean.skipped:
        raise RuntimeError((name, clean.errors, clean.failures, clean.skipped))
    with patch.object(owner, fn, omit):
        result = case(method).run()
    if result.errors or result.skipped or not counts or min(counts) <= 0:
        raise RuntimeError((name, result.errors, result.skipped, counts))
    return 'detected' if result.failures else 'survived', counts


if __name__ == '__main__':
    for item in CASES:
        status, counts = trial(*item)
        print(item[0], status, counts, flush=True)
        if status != 'detected':
            raise SystemExit(1)
