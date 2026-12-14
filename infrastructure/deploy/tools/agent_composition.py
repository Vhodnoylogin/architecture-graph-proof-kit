"""Compose original model-reviewed edits at one immutable Workflow 4 baseline."""
from importlib import import_module
import re

from agent_capture import _read, portable_receipt
import agent_workflow as worker
import dependency_graph as graph
from product_test_run import _write_new
from storage_io import filesystem_path


RUN = re.compile(r'[0-9a-f]{32}')
MAX_MEMBERS = 48


def digest(document):
    return graph.digest(graph.compact(document).encode('utf-8'))


def _artifact(directory, run, name):
    raw = _read(directory / name)
    if graph.digest(raw) != run['artifacts'].get(name):
        raise ValueError('The checked role artifact changed during composition: ' + name)
    return graph.parse(raw)


def validated_run(receipt):
    cli = import_module('local-agents')
    receipt = filesystem_path(receipt).resolve(strict=True)
    execution = cli.read_object(receipt.with_name('execution.json'))
    cli.shape(execution, ('version', 'recipe', 'receiptSha256', 'toolSha256'))
    cli.shape(execution['toolSha256'], cli.TOOL_FILES)
    if (receipt.name != 'receipt.json' or type(execution['version']) is not int or execution['version'] != 1
            or not all(cli.matches(value, cli.HEX64) for value in execution['toolSha256'].values())
            or execution['receiptSha256'] != cli.sha256(receipt)):
        raise ValueError('Use the original local model execution receipt')
    recipe = cli.portable_recipe(execution['recipe'])
    run = portable_receipt(receipt, recipe=recipe)
    checked = _read(receipt)
    if graph.digest(checked) != execution['receiptSha256'] or graph.parse(checked) != run:
        raise ValueError('The execution or receipt changed while verifying its artifacts')
    if run['status'] != 'pending-review' or not run.get('approvedPlan'):
        raise ValueError('Each member needs a completed local critique and a bound Workflow 4 plan')
    roles = {}
    for role in ('developer', 'critic'):
        config = recipe['roles'][role]
        roles[role] = {'model': config['model']['id'], 'revision': config['model']['revision'],
                       'runtime': recipe['runtime']['build'], 'effort': config['effort'],
                       'endedAt': run['stages'][role]['endedAt']}
    if roles['developer']['model'] == roles['critic']['model']:
        raise ValueError('Use distinct local developer and critic models')
    identity = {'id': run['id'], 'recipe': recipe['id'], 'receiptSha256': execution['receiptSha256'],
                'taskSha256': run['taskSha256'], 'orderedStages': list(worker.STAGES), **roles}
    return (run, identity, _artifact(receipt.parent, run, 'development-proposal.json'),
            _artifact(receipt.parent, run, 'critic-response.json'))


def _coverage(value):
    if not isinstance(value, dict):
        raise ValueError('Declare the complete set of changed files and their original ranges')
    worker._paths(list(value), 12)
    for ranges in value.values():
        if ranges == 'whole':
            continue
        if not isinstance(ranges, list) or not 1 <= len(ranges) <= 128:
            raise ValueError('Select whole or an exact list of original ranges per changed file')
        last = 0
        for pair in ranges:
            if (not isinstance(pair, list) or len(pair) != 2 or not all(type(n) is int for n in pair)
                    or not last < pair[0] <= pair[1]):
                raise ValueError('Composition needs ordered, nonoverlapping original ranges')
            last = pair[1]


def rebuild(task_root, manifest):
    """Replay members and compare their actual union with the complete declared coverage."""
    worker._shape(manifest, ('version', 'task', 'product', 'baseline', 'plan', 'journal', 'runs', 'coverage'))
    if type(manifest['version']) is not int or manifest['version'] != 1:
        raise ValueError('Expected a version 1 proposal composition')
    task = manifest['task']
    if not isinstance(task, str) or not graph.ID.fullmatch(task) or task_root.name != task:
        raise ValueError('Select the exact Workflow 4 task directory')
    from agent_review import plan_reference
    plan_reference(manifest['plan'], task)
    coverage = manifest['coverage']
    _coverage(coverage)
    runs = manifest['runs']
    if (not isinstance(runs, list) or not 2 <= len(runs) <= MAX_MEMBERS
            or not all(isinstance(run, str) and RUN.fullmatch(run) for run in runs) or len(set(runs)) != len(runs)):
        raise ValueError('Select 2–48 distinct original worker run identifiers')
    members, critiques = [], []
    bases, windows, whole = {}, {}, {}
    for run_id in sorted(runs):
        directory = filesystem_path(task_root / run_id)
        if directory.resolve(strict=True) != directory:
            raise ValueError('Composition members must be local direct attempt directories')
        run, identity, proposal, critique = validated_run(directory / 'receipt.json')
        if (run['id'] != run_id or run['task'] != task or run['product'] != manifest['product']
                or run['baseline'] != manifest['baseline'] or run['approvedPlan'] != manifest['plan']
                or run['declaredJournal'] != manifest['journal']):
            raise ValueError('All members must share the exact task, product, base, sealed plan and journal pair')
        members.append(identity)
        critiques.append({'id': run_id, 'receiptSha256': identity['receiptSha256'], 'critique': critique})
        task_doc = _artifact(directory, run, 'task.json')
        slices = task_doc.get('sourceSlices', {})
        raw = _artifact(directory, run, 'developer-response.json')
        if slices:
            source = _artifact(directory, run, 'source-blobs.json')
            for edit in raw['edits']:
                path, part = edit['path'], edit['part']
                if part == 0:
                    continue
                if path not in coverage or coverage[path] == 'whole':
                    raise ValueError('An edited part is absent from the composition coverage')
                key = tuple(slices[path][part - 1])
                edits = windows.setdefault(path, {})
                if key in edits or list(key) not in coverage[path]:
                    raise ValueError('An edited part is duplicated or outside the declared original ranges')
                if bases.setdefault(path, source[path]) != source[path]:
                    raise ValueError('Members used different original bytes for the same file')
                edits[key] = edit['content']
        for item in proposal['files']:
            path = item['path']
            if path in slices:
                continue
            if coverage.get(path) != 'whole' or path in whole:
                raise ValueError('Duplicate or undeclared whole-file replacement')
            whole[path] = item
    if whole.keys() | windows.keys() != coverage.keys():
        raise ValueError('The worker proposals leave a declared file uncovered')
    files = []
    for path, ranges in sorted(coverage.items()):
        if ranges == 'whole':
            files.append(whole[path])
            continue
        edits = windows[path]
        if sorted(edits) != [tuple(pair) for pair in ranges]:
            raise ValueError('The worker proposals leave an original range uncovered')
        original = bases[path]
        lines = worker._lines(original)
        for (first, last), replacement in sorted(edits.items(), reverse=True):
            lines[first - 1:last] = [replacement]
        content = ''.join(lines)
        if content == original:
            raise ValueError('A composed file must change its original bytes')
        files.append({'path': path, 'beforeSha256': worker._hash(original), 'afterSha256': worker._hash(content),
                      'content': content})
    proposal = {'files': files, 'rationale': 'Composed from individually reviewed source proposals.'}
    worker._bounded_artifact(proposal)
    # Only the complete Git blob must compile. Two disjoint edits can depend
    # on one another for valid Python syntax.
    for item in files:
        path = item['path']
        if path.lower().endswith(('.py', '.pyw')):
            try:
                compile(item['content'].encode('utf-8'), path, 'exec', dont_inherit=True, optimize=0)
            except SyntaxError as error:
                raise ValueError(f'Composed Python file {path}:{error.lineno or 1}: {error.msg}') from error
    evidence = {'version': 1, 'manifest': manifest, 'members': members, 'proposalSha256': digest(proposal)}
    return evidence, proposal, critiques


def _immutable(path, value):
    try:
        _write_new(path, value)
    except FileExistsError:
        if import_module('local-agents').read_object(path) != value:
            raise ValueError('Conflicting immutable composition artifact')


def compose(args):
    cli = import_module('local-agents')
    manifest = cli.read_object(filesystem_path(args.manifest))
    task = worker._path(manifest['task'])
    if not graph.ID.fullmatch(task):
        raise ValueError('Select a Workflow 4 task ID')
    task_root = args.runs.resolve(strict=True) / task
    evidence, proposal, _ = rebuild(task_root, manifest)
    run_id = digest(evidence)[:32]
    directory = filesystem_path(task_root / run_id)
    if directory.resolve() != directory or (directory / 'receipt.json').exists():
        raise ValueError('The immutable composition location conflicts with an existing worker run')
    _immutable(directory / 'development-proposal.json', proposal)
    _immutable(directory / 'composition.json', evidence)
    return {'status': 'composed-for-review', 'task': task, 'id': run_id, 'members': len(evidence['members']),
            'proposal': str(task_root / run_id / 'development-proposal.json'), 'proposalSha256': evidence['proposalSha256']}


def review_composition(directory, record, proof, changed):
    cli = import_module('local-agents')
    stored = cli.read_object(directory / 'composition.json')
    evidence, proposal, critiques = rebuild(directory.parent, stored['manifest'])
    manifest = evidence['manifest']
    if (stored != evidence or digest(evidence)[:32] != directory.name
            or proposal != cli.read_object(directory / 'development-proposal.json')):
        raise ValueError('The composition differs from the exact original worker runs')
    if (manifest['task'] != record['id'] or manifest['product'] != record['product'] or manifest['plan'] != record['plan']
            or manifest['baseline'] != changed['base'] or manifest['baseline'] != proof['productCommit']
            or manifest['journal'] != {'gitCommit': proof['journalCommit'], 'doltRevision': proof['doltRevision']}):
        raise ValueError('The composition differs from the tested base, sealed plan or journal pair')
    approved = {item['path']: {key: item[key] for key in ('beforeSha256', 'afterSha256')} for item in proposal['files']}
    if approved != changed['files']:
        raise ValueError('The tested Git change differs from the complete composed proposal')
    return {'id': directory.name, 'compositionSha256': digest(evidence), 'members': evidence['members']}, critiques
