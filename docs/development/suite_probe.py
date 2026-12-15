"""Python 3.12 unittest probe. Import and call install() before suite.run()."""
import json
import sys
import unittest
from collections import Counter
from functools import cache
from pathlib import Path

ROOT = Path.cwd().resolve()


@cache
def location(filename):
    if filename == unittest.case.__file__:
        return 'oracle'
    if not filename.startswith('<'):
        path = Path(filename)
        if path.is_relative_to(ROOT / 'infrastructure'):
            return path.relative_to(ROOT / 'infrastructure').as_posix()
    return ''


@cache
def first(code):
    return next((n for _, _, n in code.co_lines() if n and n > code.co_firstlineno), None)


def install(path):
    monitor = sys.monitoring
    tool = monitor.COVERAGE_ID
    monitor.use_tool_id(tool, 'suite-audit')
    records = {}
    current = None
    before = unittest.TextTestResult.startTest
    after = unittest.TextTestResult.stopTest

    def line(code, number):
        name = location(code.co_filename)
        if not name:
            return monitor.DISABLE
        if current is not None:
            if name == 'oracle':
                if code.co_name.startswith('assert') and number == first(code):
                    current['checks'][code.co_name] += 1
            else:
                current['lines'].setdefault(name, set()).add(number)

    monitor.register_callback(tool, monitor.events.LINE, line)

    def start(result, test):
        nonlocal current
        before(result, test)
        current = dict(lines={}, checks=Counter())
        monitor.set_events(tool, monitor.events.LINE)

    def stop(result, test):
        nonlocal current
        monitor.set_events(tool, 0)
        current['lines'] = {k: sorted(v) for k, v in current['lines'].items()}
        records[test.id()] = current
        current = None
        with open(path, 'a', encoding='utf8') as stream:
            stream.write(json.dumps([test.id(), records.pop(test.id())]) + '\n')
        after(result, test)

    unittest.TextTestResult.startTest = start
    unittest.TextTestResult.stopTest = stop
