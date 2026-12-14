"""Pure collision check only. This module cannot save or publish a Dolt revision."""
import json


def preview(base, incoming, working, keys):
    """Compare complete caller-verified table snapshots without altering any inputs.

    Keys and all table contents must come from trusted schema/host code. Include
    dependency graph and every enabled extension table; an omission is refused.
    """
    if (not all(isinstance(item, dict) for item in (base, incoming, working, keys))
            or not keys or set(base) != set(keys) or set(incoming) != set(keys) or set(working) != set(keys)):
        raise ValueError('Supply complete matching snapshots and primary keys for every table')
    changes, conflicts = {}, {}
    for table, fields in keys.items():
        if (not isinstance(table, str) or not table or not isinstance(fields, (list, tuple)) or not fields
                or len(fields) != len(set(fields)) or any(not isinstance(field, str) or not field for field in fields)):
            raise ValueError('Each table needs a complete primary key')
        def indexed(rows):
            if not isinstance(rows, list) or any(not isinstance(row, dict) or any(field not in row for field in fields) for row in rows):
                raise ValueError('A snapshot row has no complete primary key')
            out = {}
            for row in rows:
                key = tuple(json.dumps(row[field], sort_keys=True, ensure_ascii=False) for field in fields)
                if key in out:
                    raise ValueError('A snapshot has duplicate primary keys')
                out[key] = row
            return out
        old, new, live = (indexed(state[table]) for state in (base, incoming, working))
        changed = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}
        collided = {key for key in changed if live.get(key) not in (old.get(key), new.get(key))}
        changes[table] = len(changed)
        conflicts[table] = len(collided)
    return {'status': 'conflict' if any(conflicts.values()) else 'compatible-preview',
            'changedRows': changes, 'conflictingRows': conflicts, 'published': False}


def reconcile(base, incoming, saved, working, specs):
    """Compute complete three-way saved/working snapshots without mutating storage.

    A session cannot publish a key containing another writer's dirty value,
    even when its bytes happen to match. `specs` is host-derived schema with
    all fields and every primary/unique key, never model-provided selection.
    This preview is not an atomic publication or durable recovery protocol.
    """
    import copy

    states = (base, incoming, saved, working)
    if (not isinstance(specs, dict) or not specs or
            any(not isinstance(state, dict) or set(state) != set(specs) for state in states)):
        raise ValueError('Supply complete matching snapshots for every declared table')
    result_saved, result_working = {}, {}
    for table, spec in specs.items():
        if (not isinstance(table, str) or not table or not isinstance(spec, dict)
                or set(spec) != {'fields', 'keys'} or not isinstance(spec['fields'], (list, tuple))
                or not spec['fields'] or len(set(spec['fields'])) != len(spec['fields'])
                or any(not isinstance(field, str) or not field for field in spec['fields'])
                or not isinstance(spec['keys'], (list, tuple)) or not spec['keys']):
            raise ValueError('Each table needs exact fields and all unique keys')
        fields = tuple(spec['fields'])
        if any(not isinstance(key, (list, tuple)) for key in spec['keys']):
            raise ValueError('Each unique key must be a field sequence')
        keys = tuple(tuple(key) for key in spec['keys'])
        if (any(not key or len(set(key)) != len(key) or not set(key) <= set(fields) for key in keys)
                or len(set(keys)) != len(keys)):
            raise ValueError('Each table needs valid distinct unique keys')
        def encoded(row, key):
            return tuple(json.dumps(row[column], sort_keys=True, ensure_ascii=False, separators=(',', ':')) for column in key)
        def index(rows):
            if not isinstance(rows, list):
                raise ValueError('Every table snapshot must contain a complete row list')
            result, seen = {}, [set() for _ in keys]
            for row in rows:
                if not isinstance(row, dict) or set(row) != set(fields):
                    raise ValueError('Every row must contain the exact complete schema')
                for i, key in enumerate(keys):
                    value = encoded(row, key)
                    if value in seen[i]:
                        raise ValueError(f'{table}: duplicate primary or unique key')
                    seen[i].add(value)
                result[encoded(row, keys[0])] = row
            return result
        old, ours, committed, live = (index(state[table]) for state in states)
        merged = dict(committed)
        for key in old.keys() | ours.keys():
            previous, incoming_row, saved_row, working_row = old.get(key), ours.get(key), committed.get(key), live.get(key)
            if incoming_row == previous:
                continue
            if working_row != saved_row:
                raise ValueError(f'{table}: a session change overlaps an unsaved shared row')
            if saved_row not in (previous, incoming_row):
                raise ValueError(f'{table}: a session change conflicts with a saved shared row')
            if incoming_row is None:
                merged.pop(key, None)
            else:
                merged[key] = incoming_row
        combined = dict(merged)
        for key in committed.keys() | live.keys():
            if committed.get(key) == live.get(key):
                continue
            if live.get(key) is None:
                combined.pop(key, None)
            else:
                combined[key] = live[key]
        # Revalidate secondary unique keys after combining previously independent rows.
        index(list(merged.values()))
        index(list(combined.values()))
        result_saved[table] = copy.deepcopy([merged[key] for key in sorted(merged)])
        result_working[table] = copy.deepcopy([combined[key] for key in sorted(combined)])
    return {'status': 'compatible-preview', 'saved': result_saved, 'working': result_working,
            'published': False}
