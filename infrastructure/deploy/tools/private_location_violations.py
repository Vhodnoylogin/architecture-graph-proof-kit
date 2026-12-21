def private_location_violations(failedDescendant, failedDirectPath, failedLocalRoot, failedPrivateScope, failedTaskFolder):
    """Measure private-location violations as the sum of five independent counts.

    This is a pure arithmetic oracle: it performs no path checks, no I/O, and
    no mutation of module state. Each argument is an independent violation
    count, and the returned value is their sum.
    """
    return (
        failedDescendant
        + failedDirectPath
        + failedLocalRoot
        + failedPrivateScope
        + failedTaskFolder
    )
