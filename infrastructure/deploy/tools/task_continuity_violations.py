"""Count failures of task restoration conditions."""


def task_continuity_violations(failedDraftsMatch, failedIdentityMatch, failedIdleWriters,
                               failedRollbackReady, failedTreeMatch):
    return (failedDraftsMatch + failedIdentityMatch + failedIdleWriters
            + failedRollbackReady + failedTreeMatch)
