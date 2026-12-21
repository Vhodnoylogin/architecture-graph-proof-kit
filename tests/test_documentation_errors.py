from infrastructure.deploy.tools.product_documentation import documentation_errors

def test_documentation_errors():
    observed = documentation_errors(0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = documentation_errors(1, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = documentation_errors(0, 1, 0, 0)
    assert type(observed) is int and observed == 1
    observed = documentation_errors(0, 0, 1, 0)
    assert type(observed) is int and observed == 1
    observed = documentation_errors(0, 0, 0, 1)
    assert type(observed) is int and observed == 1
    observed = documentation_errors(1, 1, 1, 1)
    assert type(observed) is int and observed == 4
    observed = documentation_errors(0, 0, 2, 0)
    assert type(observed) is int and observed == 2
