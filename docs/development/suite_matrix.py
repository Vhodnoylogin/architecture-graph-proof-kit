"""Replay the existing design controls and retain per-method outcomes."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path.cwd() / 'docs/development'))
import blind_controls as design
import campaign_holdout as generator

MODULES = ['test_create_blind', 'test_blind_design', 'test_boolean_design', 'test_interval_design']
GEN = ['test_campaign_blind', 'test_campaign_protocol']


ADDITIONAL = {
    'missing-conflict-boundary': ('test_design', "return {left,right} == {'allow','deny'}",
                                  "return {left,right} == {'allow','deny'} or (left,right)==('missing','conflict')"),
    'integer-expected': ('test_interval', 'type(expected) is not bool or type(accepted) is not bool',
                         'type(expected) not in (int, bool) or type(accepted) is not bool'),
    'message-based': ('workspace', "code='test-inputs-changed',",
                      "code='test-inputs-changed' if str(exc)=='Re-read' else 'other',"),
}


def execute(family, key):
    sys.path[:0] = [str(design.TOOLS), str(design.TESTS)]
    modules = GEN if family == 'generator' else MODULES
    if key != 'baseline':
        if family == 'generator':
            module = generator.campaign
            before, after = generator.controls[int(key)]
        else:
            name, before, after = (design.FAULTS | design.FOLLOWUP | design.HOLDOUT | ADDITIONAL)[key]
            module = __import__(name)
        path = Path(module.__file__)
        src = path.read_text(encoding='utf8')
        if src.count(before) != 1:
            raise ValueError(key)
        exec(compile(src.replace(before, after), str(path), 'exec'), vars(module))
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    rows = {}

    class Record(unittest.TestResult):
        def stopTest(self, test):
            def hit(items):
                return any(getattr(t, 'test_case', t) is test for t, _ in items)
            if test.id() in rows:
                raise ValueError(test.id())
            rows[test.id()] = ('uncertain' if hit(self.errors + self.skipped + self.expectedFailures)
                               or test in self.unexpectedSuccesses else
                               'failure' if hit(self.failures) else 'pass')
            super().stopTest(test)

    with contextlib.redirect_stdout(io.StringIO()):
        suite.run(Record())
    return rows


def main():
    report = {}
    for family, keys in [('design', [*design.FAULTS, *design.FOLLOWUP, *design.HOLDOUT, *ADDITIONAL]),
                         ('generator', range(len(generator.controls)))]:
        for key in ['baseline', *keys]:
            data = json.loads(subprocess.check_output([sys.executable, '-B', __file__, family, str(key)]))
            if key == 'baseline':
                if not data or set(data.values()) != {'pass'}:
                    raise ValueError(data)
                baseline = set(data)
                report[family] = {name: dict(failures=[], uncertain=[]) for name in sorted(data)}
            if set(data) != baseline:
                raise ValueError(key)
            for name, status in data.items():
                if status != 'pass':
                    report[family][name]['failures' if status == 'failure' else 'uncertain'].append(key)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    if len(sys.argv) == 3:
        print(json.dumps(execute(*sys.argv[1:])))
    else:
        main()
