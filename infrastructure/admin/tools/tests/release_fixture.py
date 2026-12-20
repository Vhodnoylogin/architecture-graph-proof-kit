"""Pure fixture issue accounting for the architecture toolkit release checks.

This module is dependency free and exposes a single pure function, ``fixture_errors``.
It accepts exactly one mapping whose keys are ``missing``, ``unexpected``,
``incorrect`` and ``leaks``, each bound to a list, and returns the sum of the
four list lengths. Anything else is rejected with ``ValueError``.
"""


REQUIRED_KEYS = ("missing", "unexpected", "incorrect", "leaks")


def fixture_errors(issues):
    """Return the total number of reported fixture issues.

    Args:
        issues: A dict containing exactly the keys ``missing``, ``unexpected``,
            ``incorrect`` and ``leaks``, each mapped to a list.

    Returns:
        int: The sum of the four list lengths.

    Raises:
        ValueError: If ``issues`` is not a dict, does not carry exactly the four
            required keys, or if any value is not a list.
    """
    if type(issues) is not dict:
        raise ValueError("fixture issues must be provided as a dict")

    if set(issues.keys()) != set(REQUIRED_KEYS):
        raise ValueError(
            "fixture issues must contain exactly the keys: "
            + ", ".join(REQUIRED_KEYS)
        )

    total = 0
    for key in REQUIRED_KEYS:
        value = issues[key]
        if type(value) is not list:
            raise ValueError("fixture issue bucket '" + key + "' must be a list")
        total += len(value)

    return total
