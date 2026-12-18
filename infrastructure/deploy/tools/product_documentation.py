"""Pure error aggregation for exact documentation transitions."""


def documentation_errors(path_errors, base_errors, content_errors, mode_errors):
    """Only a zero total for four natural counts admits a transition."""
    counts = (path_errors, base_errors, content_errors, mode_errors)
    if any(type(value) is not int or value < 0 for value in counts):
        raise ValueError('Expected nonnegative integer mismatch counts')
    return sum(counts)
