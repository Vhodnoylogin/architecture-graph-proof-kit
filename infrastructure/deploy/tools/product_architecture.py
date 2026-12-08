"""Product architecture topology and a bounded Lean model of its contracts."""
from collections import defaultdict, deque
from graphlib import CycleError, TopologicalSorter
from importlib import import_module
import os
import subprocess
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory

import agent_lean as lean
import dependency_graph as graph


KINDS = {'product', 'requirement', 'architecture', 'module', 'module-contract', 'function', 'bug', 'backlog'}
RELATIONS = {
    'declares': ('product', 'requirement'),
    'designed-as': ('product', 'architecture'),
    'allocates': ('requirement', 'architecture'),
    'decomposes-into': ('architecture', 'module'),
    'exposes-contract': ('module', 'module-contract'),
    'contains-function': ('module', 'function'),
    'implements-contract': ('function', 'module-contract'),
    'addresses': ('module module-contract function', 'requirement'),
    'requires': ('requirement', 'requirement'),
    'uses-module': ('module', 'module'),
    'calls': ('function', 'function'),
    'bug-in': ('bug', 'module function'),
    'changes': ('backlog', 'requirement module module-contract function bug'),
}
HOME = {
    'requirement': 'declares', 'architecture': 'designed-as', 'module': 'decomposes-into',
    'module-contract': 'exposes-contract', 'function': 'contains-function',
}
PROVABLE = {'function', 'module-contract', 'requirement'}
PARAMETER = re.compile(r'[a-z][a-zA-Z_0-9]{0,39}')
SORTS = {'Bool': re.compile(r'true|false'), 'Nat': re.compile(r'0|[1-9][0-9]{0,8}'),
         'Int': re.compile(r'0|-?[1-9][0-9]{0,8}')}
PATH = re.compile(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(?:/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*')


def _shape(value, keys, label):
    if not isinstance(value, dict) or value.keys() != set(keys.split()):
        raise ValueError(f'{label}: expected fields {keys}')


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        raise ValueError(f'{label}: expected nonempty bounded text')


def _id(value, label):
    if not isinstance(value, str) or not graph.ID.fullmatch(value):
        raise ValueError(f'{label}: expected a stable ID')


def _index(items, label, *, maximum=2000):
    if not isinstance(items, list) or len(items) > maximum:
        raise ValueError(f'{label}: expected a bounded list')
    indexed = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f'{label}: expected an object')
        identifier = item.get('id')
        _id(identifier, label)
        if identifier in indexed:
            raise ValueError(f'{label}: duplicate ID {identifier}')
        indexed[identifier] = item
    return indexed


def _check_values(values, params, label):
    if not isinstance(values, dict) or values.keys() != params.keys():
        raise ValueError(f'{label}: provide a concrete value for every model parameter')
    for name, value in values.items():
        if not isinstance(value, str) or not SORTS[params[name]].fullmatch(value):
            raise ValueError(f'{label}: invalid {params[name]} literal for {name}')


def _sort(parents, label):
    try:
        return list(TopologicalSorter({key: sorted(parents[key]) for key in sorted(parents)}).static_order())
    except CycleError as error:
        raise ValueError(f'{label}: cycle {" -> ".join(error.args[1])}') from error


def _source_locator(locator, identifier):
    _shape(locator, 'path symbol', identifier)
    path, symbol = locator['path'], locator['symbol']
    if (not isinstance(path, str) or not PATH.fullmatch(path) or
            PurePosixPath(path).parts[0] in {'.git', 'local'}):
        raise ValueError(f'{identifier}: expected a canonical product source path')
    _text(symbol, f'{identifier} source symbol')


def topology(model):
    """Make the shareable portion of a validated specification explicit."""
    return {
        'product': model['product'],
        'nodes': sorted(
            ({key: node[key] for key in ('id', 'kind', 'entry', 'locator', 'title', 'state') if key in node}
             for node in model['nodes']), key=lambda item: item['id']),
        'edges': sorted(model['edges'], key=graph.edge_key),
        'judgments': sorted(
            ({key: item[key] for key in ('id', 'node', 'premises', 'obligation') if key in item}
             for item in model['judgments']), key=lambda item: item['id']),
    }


def _graph(model):
    nodes = _index(model['nodes'], 'architecture graph nodes')
    by_kind = defaultdict(set)
    for key, node in nodes.items():
        kind = node.get('kind')
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError(f'{key}: unknown architecture node kind')
        extra = {'requirement': ' entry', 'function': ' locator', 'bug': ' state', 'backlog': ' state'}
        _shape(node, 'id kind title' + extra.get(kind, ''), key)
        _text(node['title'], f'{key} title')
        by_kind[kind].add(key)
        if kind == 'function':
            _source_locator(node['locator'], key)
        if kind == 'requirement':
            _id(node['entry'], f'{key} requirement entry')
        if kind in {'bug', 'backlog'} and node['state'] not in ('open', 'closed'):
            raise ValueError(f'{key}: expected an open or closed issue')
    if by_kind['product'] != {model['product']} or len(by_kind['architecture']) != 1:
        raise ValueError('Use one named product and one architecture root')
    requirement_entries = {nodes[key]['entry'] for key in by_kind['requirement']}
    if not requirement_entries or len(requirement_entries) != len(by_kind['requirement']):
        raise ValueError('Use one node per approved requirement entry')
    if not isinstance(model['edges'], list) or len(model['edges']) > 10000:
        raise ValueError('Expected a bounded list of typed architecture edges')
    edges = set()
    outbound, inbound = defaultdict(set), defaultdict(set)
    for raw in model['edges']:
        relation, source, target = edge = graph.edge_key(raw)
        if (edge in edges or relation not in RELATIONS or source == target and relation != 'calls'
                or source not in nodes or target not in nodes):
            raise ValueError(f'Invalid or duplicate architecture edge: {edge}')
        sources, targets = RELATIONS[relation]
        if nodes[source]['kind'] not in sources.split() or nodes[target]['kind'] not in targets.split():
            raise ValueError(f'Invalid architecture endpoint types: {edge}')
        edges.add(edge)
        outbound[relation, source].add(target)
        inbound[relation, target].add(source)
    owners = {}
    for identifier, node in nodes.items():
        kind = node['kind']
        if kind in HOME:
            parents = inbound[HOME[kind], identifier]
            if len(parents) != 1:
                raise ValueError(f'{identifier}: expected exactly one incoming {HOME[kind]} edge')
            owners[identifier] = next(iter(parents))
        required = {'requirement': 'allocates', 'module': 'addresses', 'module-contract': 'addresses',
                    'function': 'addresses', 'bug': 'bug-in', 'backlog': 'changes'}
        if kind in required and not outbound[required[kind], identifier]:
            raise ValueError(f'{identifier}: missing {required[kind]} edge')
    for function in by_kind['function']:
        module = owners[function]
        contracts = outbound['implements-contract', function]
        if not contracts or any(owners[contract] != module for contract in contracts):
            raise ValueError(f'{function}: link to contracts owned by the same module')
        if not outbound['addresses', function] <= outbound['addresses', module]:
            raise ValueError(f'{function}: its module must address the same requirements')
        for callee in outbound['calls', function]:
            other_module = owners[callee]
            if other_module != module and other_module not in outbound['uses-module', module]:
                raise ValueError(f'{function}: declare the cross-module dependency before linking the call')
    for contract in by_kind['module-contract']:
        if not outbound['addresses', contract] <= outbound['addresses', owners[contract]]:
            raise ValueError(f'{contract}: its module must address the same requirements')
    _sort({key: outbound['requires', key] for key in by_kind['requirement']}, 'requirement dependencies')
    return nodes, owners, outbound, inbound


def _claim(item):
    claim = lean._target(item, 'claim')
    if any(name.startswith('agpk') for name in lean.NAME.findall(claim)):
        raise ValueError('Use public model parameters instead of generated Lean names in a claim')
    return claim


def _manifest(model):
    _shape(model, 'version product parameters lean assumptions judgments witness nodes edges', 'architecture model')
    if type(model['version']) is not int or model['version'] != 1:
        raise ValueError('Expected architecture model version 1')
    _id(model['product'], 'product')
    nodes, owners, outbound, inbound = _graph(model)
    params = model['parameters']
    if (not isinstance(params, dict) or len(params) > 32 or
            any(not isinstance(name, str) or not PARAMETER.fullmatch(name) or name.startswith('agpk') or name in lean.RESERVED
                or not isinstance(sort, str) or sort not in SORTS for name, sort in params.items())):
        raise ValueError('Use named Bool, Nat or Int parameters')
    policy = model['lean']
    _shape(policy, 'version proofIdentifiers allowedAxioms', 'Lean policy')
    version = policy['version']
    if not isinstance(version, str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?', version):
        raise ValueError('Pin the exact Lean version')
    constants = lean._names(policy, 'proofIdentifiers')
    axioms = lean._names(policy, 'allowedAxioms')
    if (axioms - lean.STANDARD_AXIOMS or
            any((name not in {'Bool.true', 'Bool.false'} and lean.RESERVED.intersection(name.split('.')))
                or 'sorryAx' in name or name.startswith('agpk')
                for name in constants)):
        raise ValueError('Use reviewed proof constants and explicitly approved standard Lean axioms')
    assumptions = _index(model['assumptions'], 'assumptions', maximum=64)
    for key, item in assumptions.items():
        _shape(item, 'id claim rationale', key)
        _text(item['rationale'], f'{key} rationale')
        _claim(item)
    judgments = _index(model['judgments'], 'judgments', maximum=128)
    if (assumptions.keys() & judgments.keys() or
            (assumptions.keys() | judgments.keys()) & (nodes.keys() | {'admission'})):
        raise ValueError('Use distinct IDs for graph nodes, assumptions and judgments')
    _check_values(model['witness'], params, 'admission witness')
    for key, item in judgments.items():
        node = nodes.get(item.get('node')) if isinstance(item.get('node'), str) else None
        if node is None or node['kind'] not in PROVABLE:
            raise ValueError(f'{key}: choose a requirement, module contract or function as proof target')
        keys = 'id node claim premises obligation control' if node['kind'] == 'requirement' else 'id node claim premises'
        _shape(item, keys, key)
        _claim(item)
    obligation_ids = set()
    for key, item in judgments.items():
        node = nodes[item['node']]
        need = node['kind'] == 'requirement'
        claim = item['claim']
        premises = item['premises']
        if (not isinstance(premises, list) or any(not isinstance(ref, str) for ref in premises)
                or len(premises) != len(set(premises)) or set(premises) - (assumptions.keys() | judgments.keys())):
            raise ValueError(f'{key}: invalid or duplicate premise')
        if any(re.sub(r'\s+', '', claim) == re.sub(r'\s+', '', (assumptions.get(ref) or judgments[ref]).get('claim', ''))
               for ref in premises):
            raise ValueError(f'{key}: the target cannot simply be assumed as a premise')
        if need:
            _id(item['obligation'], f'{key} obligation')
            if item['obligation'] in obligation_ids:
                raise ValueError(f'{key}: duplicate obligation')
            obligation_ids.add(item['obligation'])
            control = item['control']
            _shape(control, 'drop witness rationale', f'{key} counterexample')
            drop = control['drop']
            if (not isinstance(drop, str) or drop not in premises or drop not in judgments
                    or not isinstance(judgments[drop].get('node'), str)
                    or nodes.get(judgments[drop]['node'], {}).get('kind') != 'module-contract'):
                raise ValueError(f'{key}: the counterexample must remove a contributing module contract judgment')
            _check_values(control['witness'], params, f'{key} counterexample')
            _text(control['rationale'], f'{key} counterexample rationale')
        judgment_premises = set(premises) & judgments.keys()
        if node['kind'] == 'module-contract' and not judgment_premises:
            raise ValueError(f'{key}: link the module contract judgment to a modeled implementing function')
        for ref in judgment_premises:
            other = judgments[ref]['node']
            targets = {
                'requirement': inbound['addresses', node['id']] | outbound['requires', node['id']],
                'module-contract': inbound['implements-contract', node['id']],
                'function': outbound['calls', node['id']],
            }
            if (not isinstance(other, str) or other not in targets[node['kind']] or
                    need and nodes[other]['kind'] not in {'module-contract', 'requirement'}):
                raise ValueError(f'{key}: premise {ref} is not supported by a typed architecture edge')
    order = _sort({key: set(item['premises']) & judgments.keys() for key, item in judgments.items()}, 'proof dependencies')
    if not obligation_ids:
        raise ValueError('State at least one requirement-level obligation')
    return nodes, params, constants, axioms, assumptions, judgments, order


def _conjunction(expressions):
    return ' ∧ '.join(f'({term})' for term in expressions) or 'True'


def _implication(premises, conclusion):
    return ' → '.join(f'({term})' for term in [*premises, conclusion])


def _source(model, proof_terms):
    _, params, constants, _, assumptions, judgments, order = _manifest(model)
    _shape(proof_terms, 'version admission derivations counterexamples', 'proof submission')
    if type(proof_terms['version']) is not int or proof_terms['version'] != 1:
        raise ValueError('Use proof submission version 1')
    controls = {key for key, item in judgments.items() if 'control' in item}
    for field, keys in (('derivations', judgments.keys()), ('counterexamples', controls)):
        if not isinstance(proof_terms[field], dict) or proof_terms[field].keys() != keys:
            raise ValueError(f'{field}: supply a Lean proof term for each selected judgment')
    params = dict(sorted(params.items()))
    variables = ' '.join(f'({name} : {sort})' for name, sort in params.items())
    values = {key: item['claim'] for key, item in sorted({**assumptions, **judgments}.items())}
    terms, declarations = [], {}
    for number, (key, claim) in enumerate(values.items()):
        variable_types = f' {variables}' if variables else ''
        symbol = f'agpkClaim{number}'
        terms.append(f'def {symbol}{variable_types} : Prop := (\n  {claim}\n)')
        declarations[key] = symbol

    def use(key, choice=None):
        args = (params if choice is None else
                [f'({choice[name]} : {sort})' for name, sort in params.items()])
        return ' '.join([declarations[key], *args])

    audits = {}

    def theorem(key, parameters, target, candidate, *, generated=False):
        name = f'agpkCheck{len(audits)}'
        audits[name] = key
        proof = candidate if generated else lean._check_proof(candidate, constants)
        terms.append(f'theorem {name}{parameters} : (\n  {target}\n) := (\n{proof}\n)\n#print axioms {name}')

    admission = model['witness']
    theorem('admission', '', _conjunction(use(key, admission) for key in sorted(assumptions)), proof_terms['admission'])
    rule_names = {}
    for key in order:
        item = judgments[key]
        premises = item['premises']
        rule_names[key] = f'agpkCheck{len(audits)}'
        theorem(key, f' {variables}' if variables else '', _implication([use(ref) for ref in premises], use(key)),
                proof_terms['derivations'][key])
        if key in controls:
            control = item['control']
            sample = control['witness']
            remaining = [ref for ref in premises if ref != control['drop']]
            # Show that the weakened composed rule has a concrete logical counterexample.
            theorem(f'negative:{key}', '', f'¬ ({_implication([use(ref, sample) for ref in remaining], use(key, sample))})',
                    proof_terms['counterexamples'][key])
    for key in sorted(controls):
        closure = set()
        pending = [key]
        while pending:
            current = pending.pop()
            if current not in closure:
                closure.add(current)
                pending.extend(judgments.get(current, {}).get('premises', ()))
        environment = sorted(closure & assumptions.keys())
        names = {ref: f'premise{position}' for position, ref in enumerate(environment)}
        body = []
        for position, ref in enumerate(filter(closure.__contains__, order)):
            local = f'derived{position}'
            argument_names = [*params, *(names[premise] for premise in judgments[ref]['premises'])]
            call = ' '.join([rule_names[ref], *argument_names])
            body.append(f'  have {local} : ({use(ref)}) := {call}')
            names[ref] = local
        intro = ['  intro ' + ' '.join(names[ref] for ref in environment)] if environment else []
        proof = '\n'.join(['by', *intro, *body, f'  exact {names[key]}'])
        theorem(f'composed:{key}', f' {variables}' if variables else '',
                _implication([use(ref) for ref in environment], use(key)), proof, generated=True)
    return ('set_option maxHeartbeats 100000\n' + '\n\n'.join(terms) + '\n').encode('utf-8'), audits


def validate(model, proof_terms=None, *, product=None, requirements=None, obligations=None):
    nodes, _, _, _, _, judgments, _ = _manifest(model)
    if product is not None and model['product'] != product:
        raise ValueError('The architecture model belongs to a different product')
    claimed = [item for item in judgments.values() if 'obligation' in item]
    if requirements is not None and set(requirements) != {nodes[item['node']]['entry'] for item in claimed}:
        raise ValueError('The Lean architecture obligations must cover exactly the selected requirements')
    if obligations is not None and set(obligations) != {item['obligation'] for item in claimed}:
        raise ValueError('The Lean architecture obligations must match the plan obligations')
    if proof_terms is not None:
        _source(model, proof_terms)
    return topology(model)


def trace(model, node_id):
    """Return separate structure, impact and semantic premise traces for one node."""
    nodes, _, _, _, assumptions, judgments, _ = _manifest(model)
    if node_id not in nodes:
        raise ValueError(f'Unknown architecture node {node_id}')
    affected = defaultdict(list)
    for edge in model['edges']:
        relation, source, target = graph.edge_key(edge)
        if relation in {'requires', 'uses-module', 'calls', 'addresses', 'implements-contract', 'bug-in', 'changes'}:
            affected[target].append((source, edge))
        if relation in {'decomposes-into', 'exposes-contract', 'contains-function', 'implements-contract',
                        'addresses', 'bug-in', 'changes'}:
            affected[source].append((target, edge))
    seen, pending, impact = {node_id}, deque([node_id]), []
    while pending:
        source = pending.popleft()
        for target, edge in sorted(affected[source], key=lambda pair: (pair[0], graph.edge_key(pair[1]))):
            if target not in seen:
                seen.add(target)
                pending.append(target)
                impact.append({'node': target, 'via': source, 'edge': edge})
    derivations, accepted = {}, {}
    pending = deque(key for key, item in judgments.items() if item['node'] == node_id)
    while pending:
        key = pending.popleft()
        if key in assumptions:
            accepted[key] = assumptions[key]
        elif key not in derivations:
            derivations[key] = judgments[key]
            pending.extend(judgments[key]['premises'])
    return {'node': nodes[node_id], 'impact': impact,
            'judgments': list(derivations.values()), 'assumptions': list(accepted.values())}


def certificate(model, proof_terms):
    source, named = _source(model, proof_terms)
    return {
        'method': 'lean-kernel', 'status': 'proved-model', 'leanVersion': model['lean']['version'],
        'sourceSha256': graph.digest(source), 'modelSha256': graph.digest(graph.compact(model).encode()),
        'proofsSha256': graph.digest(graph.compact(proof_terms).encode()), 'admission': 'proved',
        'judgments': sorted(key for key in named.values() if ':' not in key and key != 'admission'),
        'negativeControls': sorted(key.split(':')[1] for key in named.values() if key.startswith('negative:')),
        'compositions': sorted(key.split(':')[1] for key in named.values() if key.startswith('composed:')),
    }


def validate_receipt(model, proof_terms, receipt):
    expected = certificate(model, proof_terms)
    if (not isinstance(receipt, dict) or
            set(receipt) != expected.keys() | {'axioms', 'leanExecutableSha256'}):
        raise ValueError('The Lean architecture receipt has unexpected fields')
    if {key: value for key, value in receipt.items() if key not in {'axioms', 'leanExecutableSha256'}} != expected:
        raise ValueError('The Lean architecture receipt does not match the pinned model and proof submission')
    if not isinstance(receipt['leanExecutableSha256'], str) or not graph.DIGEST.fullmatch(receipt['leanExecutableSha256']):
        raise ValueError('Expected a pinned Lean executable in the receipt')
    axioms = receipt['axioms']
    _, named = _source(model, proof_terms)
    if (not isinstance(axioms, dict) or axioms.keys() != set(named.values()) or
            any(not isinstance(names, list) or any(name not in model['lean']['allowedAxioms'] for name in names)
                for names in axioms.values())):
        raise ValueError('The Lean architecture receipt contains an invalid axiom audit')
    return receipt


def verify(model, proof_terms, binding, *, project_id=None):
    """Compile the bounded model and independently audit the named kernel theorems."""
    from resource_manager import Resources, run

    source, named = _source(model, proof_terms)
    _shape(binding, 'path sha256', 'local Lean binding')
    if not isinstance(binding['path'], str):
        raise ValueError('The local Lean binding requires an absolute executable path')
    check_file = import_module('local-agents').checked_file

    def check_executable():
        return check_file(binding['path'], binding['sha256'])

    executable = check_executable()
    requested = Resources(cpu_slots=1, ram_mib=512, vram_mib=0)
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith('LEAN_')}
    environment['NO_COLOR'] = '1'
    options = {'capture_output': True, 'env': environment, 'stdin': subprocess.DEVNULL,
               'resources': requested, 'project_id': project_id, 'prelaunch': check_executable}
    reported = run('lean', [str(executable), '--version'], timeout=20,
                   check=True, **options).stdout.decode('utf-8', errors='replace')
    detected = re.match(r'Lean \(version ([^,\s)]+)', reported)
    if not detected or detected[1] != model['lean']['version']:
        raise ValueError('Lean did not report the exact pinned version')
    with TemporaryDirectory(prefix='agpk-architecture-lean-') as directory:
        path = Path(directory) / 'Model.lean'
        path.write_bytes(source)
        result = run('lean', [str(executable), '--json', path.name], cwd=directory, timeout=120, check=False, **options)
    output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
    diagnostics = lean._diagnostics(output, 'error') + lean._diagnostics(
        output, 'warning', excluded_kinds=('linter.unusedVariables',))
    if result.returncode or diagnostics:
        detail = '\n'.join(diagnostics) if diagnostics else output.strip() or f'exit {result.returncode}'
        raise ValueError('Lean rejected the architecture proof: ' + detail[:1500])
    audits = {}
    for line in lean._diagnostics(output, 'information'):
        match = re.fullmatch(
            r"'(agpkCheck[0-9]+)' (?:does not depend on any axioms|depends on axioms: \[([^\[\]]+)\])", line)
        if not match or match[1] not in named or named[match[1]] in audits:
            raise ValueError('Unexpected Lean axiom audit')
        axioms = sorted(name.strip() for name in (match[2] or '').split(',') if name.strip())
        if set(axioms) - set(model['lean']['allowedAxioms']):
            raise ValueError('Lean reported unapproved axioms')
        audits[named[match[1]]] = axioms
    if audits.keys() != set(named.values()):
        raise ValueError('Lean did not audit every named theorem')
    return {**certificate(model, proof_terms), 'leanExecutableSha256': binding['sha256'], 'axioms': audits}


def load_binding(local, version=None):
    from resource_manager import host_state

    override = Path(local) / 'architecture-lean.json'
    if override.is_file():
        return graph.parse(override.read_bytes())
    if version:
        shared = host_state() / 'toolchains' / 'lean' / f'{version}.json'
        if shared.is_file():
            return graph.parse(shared.read_bytes())
    raise ValueError('Bind the pinned Lean in host toolchains/lean or local/architecture-lean.json')
