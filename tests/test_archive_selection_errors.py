from infrastructure.deploy.tools.archive_selection_errors import archive_selection_errors


def test_archive_selection_errors():
    observed = archive_selection_errors(0, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(1, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = archive_selection_errors(32766, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = archive_selection_errors(32767, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = archive_selection_errors(32768, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(32851, 0, 0, 0, 0, 0)
    assert type(observed) is int and observed == 84
    observed = archive_selection_errors(275, 1, 0, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(275, 0, 1, 0, 0, 0)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(275, 0, 0, 1, 0, 0)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(275, 0, 0, 0, 1, 0)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(275, 0, 0, 0, 0, 1)
    assert type(observed) is int and observed == 1
    observed = archive_selection_errors(32851, 1, 2, 3, 4, 5)
    assert type(observed) is int and observed == 99
