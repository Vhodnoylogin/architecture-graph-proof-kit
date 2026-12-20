from infrastructure.admin.tools.tests.release_fixture import fixture_errors

def _agpk_same(observed, expected):
    if type(observed) is not type(expected):
        return False
    if type(expected) is list:
        return len(observed) == len(expected) and all(_agpk_same(a, b) for a, b in zip(observed, expected))
    if type(expected) is dict:
        return (all(type(key) is str for key in observed) and observed.keys() == expected.keys()
                and all(_agpk_same(observed[key], expected[key]) for key in expected))
    return observed == expected


def test_release_fixture():
    observed = fixture_errors({'missing': [], 'unexpected': [], 'incorrect': [], 'leaks': []})
    assert _agpk_same(observed, 0)
    observed = fixture_errors({'missing': ['contract'], 'unexpected': [], 'incorrect': [], 'leaks': []})
    assert _agpk_same(observed, 1)
    observed = fixture_errors({'missing': [], 'unexpected': ['reverse'], 'incorrect': [], 'leaks': []})
    assert _agpk_same(observed, 1)
    observed = fixture_errors({'missing': [], 'unexpected': [], 'incorrect': ['depth'], 'leaks': []})
    assert _agpk_same(observed, 1)
    observed = fixture_errors({'missing': [], 'unexpected': [], 'incorrect': [], 'leaks': ['git']})
    assert _agpk_same(observed, 1)
    observed = fixture_errors({'missing': ['missing'], 'unexpected': ['unexpected'], 'incorrect': ['incorrect'], 'leaks': ['leaks']})
    assert _agpk_same(observed, 4)
