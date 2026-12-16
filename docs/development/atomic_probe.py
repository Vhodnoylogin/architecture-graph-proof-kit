"""Trusted audit process only. Each executed check gets an independent result ID."""
import json
import sys
import unittest
from collections import Counter
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from unittest.mock import NonCallableMock

from oracle_links import RULES, TESTS
from oracle_control import challenge


def install(path):
    active = None
    sites = Counter()
    controls = Counter()
    start = unittest.TextTestResult.startTest
    stop = unittest.TextTestResult.stopTest

    def begin(result, test):
        nonlocal active
        start(result, test)
        sites.clear()
        controls.clear()
        active = test

    def end(result, test):
        nonlocal active
        active = None
        with path.open('a', encoding='utf8') as stream:
            print(json.dumps([test.id(), sorted(sites)]), file=stream)
        with path.with_suffix('.atoms').open('a', encoding='utf8') as stream:
            print(json.dumps([test.id(), sorted(sites.items())]), file=stream)
        with path.with_suffix('.controls').open('a', encoding='utf8') as stream:
            print(json.dumps([test.id(), sorted(controls.items())]), file=stream)
        stop(result, test)

    @contextmanager
    def expected(test, label, cm):
        with test.subTest(oracle=label):
            with cm as caught:
                yield caught

    def wrap(fn, name):
        @wraps(fn)
        def record(self, *args, **kwargs):
            caller = sys._getframe(1)
            filename = caller.f_code.co_filename
            here = (active is not None and Path(filename).parent == TESTS
                    and caller.f_code is not challenge.__code__)
            site = (Path(filename).stem, caller.f_lineno, caller.f_lasti, name) if here else None
            del caller
            if site is None:
                return fn(self, *args, **kwargs)
            mode = challenge(name, args)
            controls[(*site, mode)] += 1
            sites[site] += 1
            label = (*site, sites[site])
            if name in ('assertRaises', 'assertRaisesRegex') and len(args) == (
                    1 if name == 'assertRaises' else 2):
                return expected(active, label, fn(self, *args, **kwargs))
            with active.subTest(oracle=label):
                return fn(self, *args, **kwargs)
        return record

    for cls in (unittest.TestCase, NonCallableMock):
        for name in list(vars(cls)):
            if name.startswith('assert') and name[6:] in RULES:
                setattr(cls, name, wrap(getattr(cls, name), name))
    unittest.TextTestResult.startTest = begin
    unittest.TextTestResult.stopTest = end
