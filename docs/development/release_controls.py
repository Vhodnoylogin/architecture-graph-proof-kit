"""Exercise source audit controls and actual modules extracted from the candidate."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def run(root):
    tools = root/'infrastructure/deploy/tools'
    if not tools.is_dir():
        raise ValueError('Expected extracted package root')
    # Copy just the probes. Their normal source-relative bootstrap cannot find
    # the developer checkout. Load the toolkit exclusively from this package.
    with tempfile.TemporaryDirectory() as tmp:
        probes = Path(tmp)/'docs/development'
        probes.mkdir(parents=True)
        for name in ('retained_check', 'isolation_check', 'inline_check', 'session_route_check', 'alias_faults'):
            shutil.copyfile(HERE/(name+'.py'), probes/(name+'.py'))
        sys.path[:0] = [str(probes), str(tools), str(tools/'hooks'), str(HERE)]
        import unittest
        import alias_faults
        suites = {}
        for name in ('retained_check', 'isolation_check', 'inline_check', 'session_route_check', 'trace_check'):
            tests = unittest.defaultTestLoader.loadTestsFromName(name)
            result = tests.run(unittest.TestResult())
            if not result.wasSuccessful() or result.skipped or not result.testsRun:
                raise RuntimeError((name, result.failures, result.errors, result.skipped))
            suites[name] = result.testsRun
        alias_faults.check()
        for module in ('scoped_save', 'workspace', 'workspace_isolation', 'workspace_layout', 'cycle-client-hook'):
            if not Path(sys.modules[module].__file__).resolve().is_relative_to(tools):
                raise RuntimeError('Wrong toolkit source: '+module)
    control = subprocess.check_output([sys.executable,'-I','-B','-c',
        'import sys,runpy;sys.path.insert(0,sys.argv[1]);runpy.run_module("atomic_check",run_name="__main__")',
        str(HERE)], cwd=HERE.parents[1], text=True, timeout=60)
    if control.strip() != 'Three independent failures including missing exception':
        raise RuntimeError('Atomic runner negative controls missing')
    return dict(suites=suites, keyFaults=2, runnerFailures=3)


if __name__ == '__main__':
    print(json.dumps(run(Path(sys.argv[1]).resolve(strict=True))))
