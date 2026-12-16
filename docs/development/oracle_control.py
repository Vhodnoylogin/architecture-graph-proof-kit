"""Exercise an assertion with a violating observation, never rerun its subject."""
import unittest
from unittest.mock import Mock


def challenge(name, args):
    case = unittest.TestCase()
    bad = object()
    # Only inert operands here. Do not call arbitrary equality, membership or
    # exception factories on live objects a second time.
    examples = {
        'Equal': (1, 0), 'NotEqual': (1, 1), 'True': (False,), 'False': (True,),
        'Less': (1, 1), 'LessEqual': (2, 1), 'Greater': (1, 1), 'GreaterEqual': (0, 1),
        'Is': (bad, object()), 'IsNone': (bad,), 'IsInstance': (1, str),
        'NotIsInstance': (1, int), 'CountEqual': ([1], [1, 1]), 'In': (1, []),
        'NotIn': (1, [1]), 'Regex': ('', 'x'),
    }
    kind = name.removeprefix('assert')
    mode = 'relation'
    try:
        if kind in ('Raises', 'RaisesRegex'):
            mode = 'missing-exception'
            with getattr(case, name)(*args[:1 if kind == 'Raises' else 2]):
                pass
        elif kind.startswith('_'):
            mode = 'wrong-call-count'
            target = Mock()
            if kind in ('_not_called', '_called_once'):
                target()
            if kind == '_called_once':
                target()
            getattr(target, name)()
        else:
            sample = examples[kind]
            if kind == 'Equal' and type(args[1]) in (int, bool, str, bytes, type(None)):
                mode = 'expected-literal'
                sample = (None if args[1] is not None else 1, args[1])
            elif kind == 'NotEqual' and type(args[1]) in (int, bool, str, bytes, type(None)):
                mode = 'expected-literal'
                sample = (args[1], args[1])
            elif kind == 'Is':
                mode = 'distinct-identity'
                sample = (bad, args[1])
            getattr(case, name)(*sample)
    except AssertionError:
        return mode
    raise RuntimeError('Undetected oracle control: ' + name)
