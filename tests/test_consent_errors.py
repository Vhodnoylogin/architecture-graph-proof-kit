from infrastructure.deploy.tools.owner_consent import consent_errors


def test_consent_errors():
    observed = consent_errors(0, 0, 0, 0)
    assert type(observed) is int
    assert observed == 0
    observed = consent_errors(1, 0, 0, 0)
    assert type(observed) is int
    assert observed == 1
    observed = consent_errors(0, 1, 0, 0)
    assert type(observed) is int
    assert observed == 1
    observed = consent_errors(0, 0, 1, 0)
    assert type(observed) is int
    assert observed == 1
    observed = consent_errors(0, 0, 0, 1)
    assert type(observed) is int
    assert observed == 1
    observed = consent_errors(1, 1, 1, 1)
    assert type(observed) is int
    assert observed == 4
    observed = consent_errors(0, 0, 2, 0)
    assert type(observed) is int
    assert observed == 2
