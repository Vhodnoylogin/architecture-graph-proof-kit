from infrastructure.deploy.tools.intent_projection_violations import intent_projection_violations

def test_intent_projection_violations():
    observed = intent_projection_violations(0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = intent_projection_violations(1, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = intent_projection_violations(0, 1, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = intent_projection_violations(0, 0, 1, 0, 0)
    assert type(observed) is int and observed == 1
    observed = intent_projection_violations(0, 0, 0, 1, 0)
    assert type(observed) is int and observed == 1
    observed = intent_projection_violations(0, 0, 0, 0, 1)
    assert type(observed) is int and observed == 1
    observed = intent_projection_violations(1, 1, 1, 1, 1)
    assert type(observed) is int and observed == 5
    observed = intent_projection_violations(2, 3, 0, 1, 2)
    assert type(observed) is int and observed == 8
