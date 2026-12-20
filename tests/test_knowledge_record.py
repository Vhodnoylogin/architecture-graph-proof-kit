from infrastructure.deploy.tools.product_knowledge_record import knowledge_record_errors

def _agpk_same(observed, expected):
    if type(observed) is not type(expected):
        return False
    if type(expected) is list:
        return len(observed) == len(expected) and all(_agpk_same(a, b) for a, b in zip(observed, expected))
    if type(expected) is dict:
        return (all(type(key) is str for key in observed) and observed.keys() == expected.keys()
                and all(_agpk_same(observed[key], expected[key]) for key in expected))
    return observed == expected


def test_knowledge_record():
    observed = knowledge_record_errors({'path': [], 'base': [], 'content': [], 'mode': []})
    assert _agpk_same(observed, 0)
    observed = knowledge_record_errors({'path': ['alias'], 'base': [], 'content': [], 'mode': []})
    assert _agpk_same(observed, 1)
    observed = knowledge_record_errors({'path': [], 'base': ['stale-source'], 'content': [], 'mode': []})
    assert _agpk_same(observed, 1)
    observed = knowledge_record_errors({'path': [], 'base': [], 'content': ['unreviewed'], 'mode': []})
    assert _agpk_same(observed, 1)
    observed = knowledge_record_errors({'path': [], 'base': [], 'content': [], 'mode': ['symlink']})
    assert _agpk_same(observed, 1)
    observed = knowledge_record_errors({'path': [], 'base': [], 'content': ['duplicate', 'unrelated'], 'mode': []})
    assert _agpk_same(observed, 2)
    observed = knowledge_record_errors({'path': ['escape'], 'base': ['wrong-parent'], 'content': ['stale'], 'mode': ['executable']})
    assert _agpk_same(observed, 4)
