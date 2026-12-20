from infrastructure.deploy.tools.task_continuity_violations import task_continuity_violations

def test_task_continuity_violations():
    observed = task_continuity_violations(0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = task_continuity_violations(1, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = task_continuity_violations(0, 1, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = task_continuity_violations(0, 0, 1, 0, 0)
    assert type(observed) is int and observed == 1
    observed = task_continuity_violations(0, 0, 0, 1, 0)
    assert type(observed) is int and observed == 1
    observed = task_continuity_violations(0, 0, 0, 0, 1)
    assert type(observed) is int and observed == 1
    observed = task_continuity_violations(1, 1, 1, 1, 1)
    assert type(observed) is int and observed == 5
    observed = task_continuity_violations(2, 3, 0, 1, 2)
    assert type(observed) is int and observed == 8
