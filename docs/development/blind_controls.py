"""Run after freezing both suites. Alter only module objects in a fresh process."""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "infrastructure/deploy/tools"
TESTS = ROOT / "infrastructure/admin/tools/tests"
FAULTS = {
    "missing-as-deny": ("test_design", "if no else 'missing'", "if no else 'deny'"),
    "ignore-conflict": ("test_design", "status = 'conflict'", "status = 'allow'"),
    "wrong-axis": ("test_design", "reversed(inputs)", "inputs"),
    "drop-last-edge": ("test_design", "boundaries=pairs,", "boundaries=pairs[:-1],"),
    "vacuous": ("test_design", "if ready else", "if True else"),
    "exclude-high": ("test_interval", "value <= contract", "value < contract"),
    "duplicate-sample": ("test_interval", "samples = points(contract)", "samples = points(contract) + points(contract)[-1:]"),
    "omit-inner": ("test_interval", "lo+1,hi-1,", ""),
    "accept-bool": ("test_interval", "type(n) is not int", "not isinstance(n,int)"),
    "unsafe-limit": ("test_interval", "2**53-2", "2**53-1"),
    "discard-history": ("test_interval", "sorted(newer-older)", "[]"),
    "ignore-state": ("test_interval", "return before==after", "return True"),
    "allow-missing": ("test_interval", "if type(before) is not bytes or type(after) is not bytes:\n        return None", "if False:\n        return None"),
}


# Selected after comparison, not part of the blind experiment.
FOLLOWUP = {
    "lost-freshness": ("test_design", "            confirm_inputs()\n            if not code:", "            pass\n            if not code:"),
    "invert-vectors": ("test_design", "expected=row['verdict']=='allow')", "expected=row['verdict']!='allow')"),
    "negative-lower": ("test_interval", "return contract['lower'] <= value", "return max(0,contract['lower']) <= value"),
    "no-source-hash": ("test_interval", "if sha256(raw).hexdigest()!=ref['sha256']:", "if False:"),
    "no-rejection-guard": ("test_interval", "if contract['rejection']!='unchanged':", "if False:"),
    "hide-unused-axis": ("test_design", "unvaried=sorted(set(inputs)-varied)", "unvaried=sorted(set(inputs)-varied) if len(inputs)==1 else []"),
}


# Post-review check, excluded from both comparison series.
FOLLOWUP["int-y"] = ("test_design", "inputs=dict(zip(inputs,bits))",
                     'inputs={k:int(v) if k=="y" else v for k,v in zip(inputs,bits)}')


# Fresh probes selected after freezing the second independent suite.
HOLDOUT = {
    "float-input": ("test_interval", "inputs={name:x}", "inputs={name:float(x)}"),
    "bool-index": ("test_interval", "low=i,high=i+1", "low=i if i else False,high=i+1"),
    "empty-parent": ("test_interval", "    return parent\n", "    return {}\n"),
    "render-mutation": ("test_interval", "self.assertEqual(before, after)", "self.assertEqual(before, before)"),
    "drop-retired": ("test_interval", "sorted(older-newer)", "[]"),
    "midpoint-hole": ("test_interval", "return contract['lower'] <= value", "return value != 0 and contract['lower'] <= value"),
    "ignore-axis-limit": ("test_design", "len(inputs) <= 8", "len(inputs) <= 9"),
}


def run(fault, modules):
    sys.path[:0] = [str(TOOLS), str(TESTS)]
    if fault != "baseline":
        name, before, after = (FAULTS | FOLLOWUP | HOLDOUT)[fault]
        module = __import__(name)
        path = Path(module.__file__)
        source = path.read_text(encoding="utf-8")
        if source.count(before) != 1:
            raise ValueError(f"Review injection for {fault}")
        exec(compile(source.replace(before, after), str(path), "exec"), vars(module))
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TestResult()
    suite.run(result)
    print(fault, result.testsRun, len(result.failures), len(result.errors), len(result.skipped))
    if fault != "baseline" and (result.errors or result.skipped):
        print("inconclusive", fault)
    elif fault == "baseline" or not result.testsRun:
        for test, detail in result.errors + result.failures:
            print(test, detail)
        if not result.wasSuccessful() or result.skipped or not result.testsRun:
            raise SystemExit(1)
    else:
        for test, detail in result.failures + result.errors:
            print(test, detail.splitlines()[-1])


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run(sys.argv[1], sys.argv[2:])
    else:
        for modules in (["test_create_blind"], ["test_blind_design"], ["test_boolean_design", "test_interval_design"]):
            print(modules, flush=True)
            for fault in ["baseline", *FAULTS, *FOLLOWUP, *HOLDOUT]:
                subprocess.run([sys.executable, "-B", __file__, fault, *modules], check=True)
