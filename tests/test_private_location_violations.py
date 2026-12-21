from infrastructure.deploy.tools.private_location_violations import private_location_violations

def test_private_location_violations():
    observed = private_location_violations(0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = private_location_violations(1, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = private_location_violations(0, 1, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = private_location_violations(0, 0, 1, 0, 0)
    assert type(observed) is int and observed == 1
    observed = private_location_violations(0, 0, 0, 1, 0)
    assert type(observed) is int and observed == 1
    observed = private_location_violations(0, 0, 0, 0, 1)
    assert type(observed) is int and observed == 1
    observed = private_location_violations(1, 1, 1, 1, 1)
    assert type(observed) is int and observed == 5
    observed = private_location_violations(2, 3, 0, 1, 2)
    assert type(observed) is int and observed == 8
