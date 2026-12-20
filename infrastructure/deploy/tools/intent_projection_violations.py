"""Count failed checks for a proposed interpretation of one request."""


def intent_projection_violations(failedChecksLinked, failedIntentMapped, failedMethodLinked,
                                 failedSourceBound, failedVerifiedReadback):
    return (failedChecksLinked + failedIntentMapped + failedMethodLinked
            + failedSourceBound + failedVerifiedReadback)
