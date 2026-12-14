"""Typed JSON fixtures and deterministic projections to Lean Int/Nat parameters."""
import json


PROFILE = 'python-structured-oracle-v1'
MAX_INTEGER = 999_999_999
MAX_DEPTH = 12
MAX_BYTES = 32 * 1024
MAX_OBSERVATION_BYTES = 2048
MISSING = object()


def canonical(value, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError('Structured oracle JSON is nested too deeply')
    kind = type(value)
    if kind is dict and len(value) <= 128 and all(type(key) is str and len(key) <= 1024 for key in value):
        for item in value.values():
            canonical(item, depth + 1)
    elif kind is list and len(value) <= 128:
        for item in value:
            canonical(item, depth + 1)
    elif not (value is None or kind is bool or kind is int and abs(value) <= MAX_INTEGER
              or kind is str and len(value) <= 1024):
        raise ValueError('Structured oracle cases require bounded exact JSON types without floats')
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'))
    if len(encoded) > MAX_BYTES:
        raise ValueError('Structured oracle JSON exceeds the size limit')
    return encoded


def _path(value, path):
    for key in path:
        if type(value) is dict and type(key) is str:
            value = value.get(key, MISSING)
        elif type(value) is list and type(key) is int and key < len(value):
            value = value[key]
        else:
            return MISSING
    return value


def _project(value, entry):
    item = _path(value, entry['path'])
    op = entry['op']
    if op == 'presence':
        return int(item is not MISSING)
    if item is MISSING and 'ifMissing' in entry:
        return entry['ifMissing']
    if op == 'length' and type(item) in {list, dict}:
        return len(item)
    if op == 'value' and type(item) in {int, bool}:
        return int(item)
    raise ValueError('Structured oracle projection does not match the case type or path')


def cases(policy, *, max_parameters, integer):
    projection = policy['projection']
    if not isinstance(projection, dict) or projection.keys() != {'inputs', 'outputs'}:
        raise ValueError('Structured oracle projection requires inputs and outputs')
    inputs, outputs = projection['inputs'], projection['outputs']
    if not isinstance(inputs, list) or len(inputs) > max_parameters:
        raise ValueError('Structured oracle has too many projection inputs')
    for entry in inputs:
        if (not isinstance(entry, dict) or entry.keys() not in ({'path', 'op'}, {'path', 'op', 'ifMissing'})
                or entry['op'] not in ('value', 'length', 'presence')
                or not isinstance(entry['path'], list) or not 1 <= len(entry['path']) <= MAX_DEPTH
                or type(entry['path'][0]) is not int
                or any(not (type(key) is str and len(key) <= 1024 or integer(key) and key >= 0)
                       for key in entry['path'])
                or ('ifMissing' in entry and (entry['op'] == 'presence' or not integer(entry['ifMissing'])))):
            raise ValueError('Invalid structured oracle projection input')
    if not isinstance(outputs, list) or not 2 <= len(outputs) <= 24:
        raise ValueError('Structured oracle needs a bounded output registry with at least two values')
    registry = [canonical(value) for value in outputs]
    if any(len(value) > MAX_OBSERVATION_BYTES for value in registry):
        raise ValueError('Structured oracle observations exceed the proof size limit')
    if len(registry) != len(set(registry)):
        raise ValueError('Structured oracle output registry contains duplicate exact values')
    projected = []
    for case in policy['cases']:
        args = [_project(case['args'], entry) for entry in inputs]
        try:
            expected, violating = (registry.index(canonical(case[key])) for key in ('expected', 'violating'))
        except ValueError as error:
            raise ValueError('Structured oracle outputs must occur in the exact output registry') from error
        if expected == violating:
            raise ValueError('Structured oracle compliant and fault outputs must differ')
        projected.append({'args': args, 'expected': expected, 'violating': violating})
    return projected


# Standalone Python code appended to a generated test. It compares the whole observation without
# Python's bool/int equivalence, container coercion or user-defined equality in product outputs.
TYPED_EQUALITY = '''\
def _agpk_same(observed, expected):
    if type(observed) is not type(expected):
        return False
    if type(expected) is list:
        return len(observed) == len(expected) and all(_agpk_same(a, b) for a, b in zip(observed, expected))
    if type(expected) is dict:
        return (all(type(key) is str for key in observed) and observed.keys() == expected.keys()
                and all(_agpk_same(observed[key], expected[key]) for key in expected))
    return observed == expected
'''
