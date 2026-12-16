"""Challenge the actual key projection against both controls, in memory only."""
import inspect
import unittest
from unittest.mock import patch

from isolation_check import VolumeIdentity
import workspace_isolation as subject


def run(projection):
    original = inspect.getsource(subject.inspect_links)
    scope = {}
    # Project both lookup keys identically. Preserve all the traversal and reporting code.
    for side in ("source", "destination"):
        line = f"for key, path in _linked({side},coverage['{side}']):"
        if original.count(line) != 1:
            raise RuntimeError("Review identity projection targets")
        original = original.replace(line, line+"\n        key = "+projection)
    exec(compile(original, "<isolated-key-control>", "exec"), vars(subject), scope)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(VolumeIdentity)
    with patch("isolation_check.inspect_links", scope["inspect_links"]):
        result = suite.run(unittest.TestResult())
    if result.errors or result.skipped or result.testsRun != 2:
        raise RuntimeError((result.errors, result.skipped, result.testsRun))
    return [case.id().split(".")[-1] for case, _ in result.failures]


def check():
    for key, expected in (("key", []), ("key[1]", ["test_same_inode_on_another_volume"]),
                          ("key[0]", ["test_same_volume_different_inode"])):
        failures = run(key)
        if failures != expected:
            raise RuntimeError((key, failures))


if __name__ == "__main__":
    check()
    print("Both key component faults detected independently")
