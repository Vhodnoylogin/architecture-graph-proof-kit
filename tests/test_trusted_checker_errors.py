from infrastructure.deploy.tools.trusted_checker_errors import trusted_checker_errors


def test_trusted_checker_errors():
    observed = trusted_checker_errors(0, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = trusted_checker_errors(1, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = trusted_checker_errors(0, 1, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = trusted_checker_errors(0, 0, 1, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = trusted_checker_errors(0, 0, 0, 1, 0, 0)
    assert type(observed) is int and observed == 1
    observed = trusted_checker_errors(0, 0, 0, 0, 1, 0)
    assert type(observed) is int and observed == 1
    observed = trusted_checker_errors(0, 0, 0, 0, 0, 1)
    assert type(observed) is int and observed == 1
    observed = trusted_checker_errors(2, 1, 2, 3, 4, 5)
    assert type(observed) is int and observed == 17
    observed = trusted_checker_errors(0, 4, 0, 0, 0, 3)
    assert type(observed) is int and observed == 7
