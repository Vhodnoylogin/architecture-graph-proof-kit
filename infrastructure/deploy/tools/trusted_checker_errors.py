"""Count defects measured by the predecessor during isolated replay."""


def trusted_checker_errors(selfApprovals, changedClosure, missingTests, invalidProofs,
                           unreviewedScope, brokenReplay):
    return selfApprovals + changedClosure + missingTests + invalidProofs + unreviewedScope + brokenReplay
