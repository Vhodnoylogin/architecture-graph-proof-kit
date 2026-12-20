"""Count independently observed problems in an exact knowledge transition."""


def knowledge_record_errors(issues):
    if (type(issues) is not dict or set(issues) != {'path', 'base', 'content', 'mode'}
            or any(type(bucket) is not list for bucket in issues.values())):
        raise ValueError('Expected four lists of knowledge record issues')
    return sum(map(len, issues.values()))
