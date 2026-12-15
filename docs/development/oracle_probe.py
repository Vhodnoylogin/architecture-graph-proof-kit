"""Observe real unittest calls. Run only inside a disposable test process."""
import json
import sys
import unittest
from functools import wraps
from pathlib import Path
from unittest.mock import NonCallableMock

TESTS = Path.cwd() / 'infrastructure/admin/tools/tests'


def install(path):
    active = None
    entries = {}
    start = unittest.TextTestResult.startTest
    stop = unittest.TextTestResult.stopTest

    def begin(result, test):
        nonlocal active
        start(result, test)
        entries.clear()
        active = test

    def end(result, test):
        nonlocal active
        active = None
        with path.open('a', encoding='utf8') as stream:
            print(json.dumps([test.id(), sorted(entries)]), file=stream)
        stop(result, test)

    def wrap(fn, name):
        @wraps(fn)
        def record(self, *args, **kwargs):
            caller = sys._getframe(1)
            filename = caller.f_code.co_filename
            here = active is not None and Path(filename).parent == TESTS
            site = (Path(filename).stem, caller.f_lineno, caller.f_lasti, name) if here else None
            del caller
            result = fn(self, *args, **kwargs)
            if site and active is not None:
                entries[site] = True
            return result
        return record

    for cls in (unittest.TestCase, NonCallableMock):
        for name in list(vars(cls)):
            if name.startswith('assert') and callable(getattr(cls, name)):
                setattr(cls, name, wrap(getattr(cls, name), name))
    unittest.TextTestResult.startTest = begin
    unittest.TextTestResult.stopTest = end
