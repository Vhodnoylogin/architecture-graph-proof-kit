"""Recheck literal-masked matches on disposable fixtures. Run from the checkout root."""
import inspect
from pathlib import Path
import sys
import textwrap
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path.cwd()/'infrastructure/admin/tools/tests'))
import test_interval_design as bounds
import test_dolt_subject as db
import test_semantic_tags as tags
import test_workspace_lifecycle as tasks
import dolt_contract
import workspace_inventory


def outcomes(case, names):
    result = unittest.TestResult()
    unittest.TestSuite(case('test_'+name) for name in names).run(result)
    if result.errors or result.skipped or result.testsRun != len(names):
        raise RuntimeError((result.errors,result.skipped))
    return [test.id().split('.')[-1][5:] for test, _ in result.failures]


def trial(case, names, owner, method, before, after):
    source = getattr(owner,method)
    text = textwrap.dedent(inspect.getsource(source))
    if text.count(before)!=1:
        raise ValueError((method,before))
    local = {}
    exec(compile(text.replace(before,after),'<private-control>','exec'),source.__globals__,local)
    with patch.object(owner,method,local[method]):
        return outcomes(case,names)


def main():
    iv = bounds.intervals
    tag = tags.semantic_tags.TagDictionary
    cohorts = [
        (bounds.IntervalDesign, ['unchanged_rejected_state','changed_rejected_state','missing_rejected_state',
                                'nonboolean_observation','wrong_decision_without_state'], [
            (iv,'compare','return before==after','return False'),
            (iv,'compare','return before==after','return True'),
            (iv,'compare','not bytes:\n        return None','not bytes:\n        return False'),
            (iv,'compare','type(accepted) is not bool','not isinstance(accepted,int)'),
            (iv,'compare','if accepted is not expected:\n        return False','if accepted is not expected:\n        return None')]),
        (db.ContractParsingTests, ['reserves_graph_names_case_insensitively','checks_are_single_select_statements'], [
            (dolt_contract,'_distinct','name.casefold()', 'name'),
            (dolt_contract,'_select',"r';|--", "r'--")]),
        (tags.SemanticTagTests,['normalize_english_phrase','resolve_russian_phrase'], [
            (tag,'resolve','key = normalize(raw)','key = raw.strip().casefold()'),
            (tag,'resolve','key = normalize(raw)','key = normalize(raw) if raw.isascii() else ""')]),
        (tags.SemanticTagTests,['no_partial_lock','no_partial_castle'], [
            (tag,'resolve','ids = set(self._aliases.get(key, ()))',
             'ids = {v for k, vs in self._aliases.items() if k.endswith(key) for v in vs}'),
            (tag,'resolve','key = normalize(raw)','key = normalize(raw).split()[-1]')]),
        (tasks.WorkspaceTest,['resume_checkpoint_on_real_git_and_federation',
                              'project_cleanup_requires_exact_report_and_unchanged_group'], [
            (tasks.Task,'_clean',"return t['receipt']","return t['receipt'] if 'maintenance' in t else dict(t['receipt'], results={})"),
            (workspace_inventory,'_inspect',"reason='changed-files'", "reason='unchanged'")])]
    report={}
    for case,names,faults in cohorts:
        if outcomes(case,names):
            raise RuntimeError('Unmodified tests failed')
        for name,fault in zip(names,faults,strict=True):
            row=trial(case,names,*fault)
            print(name,row,flush=True)
            report[case.__module__+'.'+case.__name__+'.test_'+name]=row
    return report


if __name__=='__main__':
    results=main()
    if any(hits != [test.split('.test_')[-1]] for test,hits in results.items()):
        raise RuntimeError('Review survivor or shared detection')
