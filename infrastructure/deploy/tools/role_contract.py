# Ordered adapter preferences. Free delegation always requires a separate lead decision.
BASE = {
    'brain': (1, ['lead-model','local-agent'], 'decide'),
    'critic': (0, ['provider-agent','local-agent'], 'independent-review'),
    'routine': (0, ['local-agent','provider-agent'], 'bounded-task'),
    'free': (0, ['provider-agent','local-agent'], 'delegated-task'),
    'verifier': (0, ['formal-tool'], 'check-model'),
    'utility': (0, ['deterministic-tool'], 'repeatable-operation'),
    'graph': (1, ['graph-store'], 'task-subgraph'),
    'history': (1, ['version-store'], 'revision-replay'),
}

