"""Exercise an enrolled product and its consumer through the installed package CLI."""

from hashlib import sha256
import json
from pathlib import Path
from time import monotonic, sleep
import re
import subprocess
import sys

TOOLS = Path('infrastructure/deploy/tools')
LEDGER = Path('infrastructure/admin/tools/ledger.py')
DEVELOP = TOOLS / 'product-development.py'
GATE = TOOLS / 'product-gate.py'
DEPENDENCY = TOOLS / 'dependency-graph.py'
PROVIDER = 'counter'
CONSUMER = 'counter-reader'
PLAN_ID = 'bound-counter'
ORIGIN = 'https://example.invalid/acceptance/counter'
ACCEPTANCE = {
    'status': 'required',
    'scenario': 'counter-cli-zero-input',
    'criteria': ['The command prints 1 for input 0'],
}


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


def edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')
    return path


def write_json(path, value):
    return write(path, json.dumps(value, indent=2) + '\n')


def expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def refused(fixture, cwd, reason, *argv, env=None, input_text=None):
    command = list(map(str, argv))
    run = subprocess.run(command, cwd=cwd, env=env or fixture.env, input=input_text,
                         capture_output=True, encoding='utf-8', errors='replace', timeout=180)
    fixture.commands.append({'command': command, 'directory': str(cwd), 'exitCode': run.returncode,
                             'expectedRejection': reason})
    output = run.stdout + run.stderr
    expect(run.returncode != 0 and reason in output, f'Expected rejection {reason!r}: {output}')


def counter_architecture(fixture, journal, scope):
    # The runtime correspondence hypothesis is checked separately through the actual CLI.
    from product_architecture import topology

    def item(identifier, kind, title, **attributes):
        return {'id': identifier, 'kind': kind, 'title': title, **attributes}

    chosen = json.loads(fixture.lean_binding.read_text(encoding='utf-8-sig'))
    version = fixture.checked(journal, sys.executable, journal / TOOLS / 'resource-manager.py', 'run',
                              '--tool', 'lean-version', '--cpu-slots', '1', '--ram-mib', '128',
                              '--timeout', '20', '--', chosen['path'], '--version')
    lean_version = re.match(r'Lean \(version ([^,\s)]+)', version)[1]
    write_json(Path(fixture.env['AGPK_HOST_STATE']) / 'toolchains/lean' / f'{lean_version}.json', chosen)
    ports = 'observed = Nat.succ value'
    model = {
        'version': 2, 'product': PROVIDER, 'parameters': {'observed': 'Nat', 'value': 'Nat'},
        'inputParameters': ['value'],
        'lean': {'version': lean_version,
                 'proofIdentifiers': ['rfl', 'Eq.symm', 'Eq.trans', 'Nat.noConfusion', 'True.intro', 'Nat.succ'],
                 'allowedAxioms': []},
        'assumptions': [{'id': 'cli-refinement', 'claim': ports, 'scope': 'component',
                         'rationale': 'The exact runtime CLI converts its response according to the modeled increment.'}],
        'judgments': [
            {'id': 'increment-step', 'node': 'increment-function',
             'claim': 'Nat.succ value = value + 1', 'premises': []},
            {'id': 'increment-postcondition', 'node': 'increment-post',
             'claim': 'value + 1 = Nat.succ value', 'premises': ['increment-step']},
            {'id': 'cli-step', 'node': 'cli-function',
             'claim': 'Nat.succ value = observed', 'premises': ['cli-refinement']},
            {'id': 'cli-postcondition', 'node': 'cli-post', 'claim': ports, 'premises': ['cli-step']},
            {'id': 'observable-increment', 'node': 'increment-req', 'claim': 'observed = value + 1',
             'premises': ['increment-postcondition', 'cli-postcondition'], 'obligation': 'increment-obligation',
             'domain': {'admissible': 'True', 'classes': [
                 {'id': 'natural-input', 'condition': 'True', 'outcome': ports, 'witness': {'value': '0'}},
             ]},
             'control': {'drop': 'cli-postcondition', 'class': 'natural-input',
                         'witness': {'observed': '0', 'value': '0'},
                         'rationale': 'Without the CLI contract, the CLI may print 0 for input 0.'}},
        ],
        'witness': {'value': '0', 'observed': '1'},
        'nodes': [
            item(PROVIDER, 'product', 'Counter'),
            item('increment-req', 'requirement', 'A nonnegative input yields the input plus one', entry='increment'),
            item('counter-design', 'architecture', 'Counter architecture'),
            item('compute', 'module', 'Increment computation'),
            item('cli', 'module', 'CLI adapter'),
            item('increment-post', 'module-contract', 'Increment calculation'),
            item('cli-post', 'module-contract', 'CLI response binds the increment result'),
            item('increment-function', 'function', 'Increment', locator={'path': 'counter.py', 'symbol': 'increment'}),
            item('cli-function', 'function', 'CLI entry point', locator={'path': 'counter.py', 'symbol': '__main__'}),
        ],
        'edges': [
            edge('declares', PROVIDER, 'increment-req'), edge('designed-as', PROVIDER, 'counter-design'),
            edge('allocates', 'increment-req', 'counter-design'),
            edge('decomposes-into', 'counter-design', 'compute'), edge('decomposes-into', 'counter-design', 'cli'),
            edge('exposes-contract', 'compute', 'increment-post'), edge('exposes-contract', 'cli', 'cli-post'),
            edge('contains-function', 'compute', 'increment-function'), edge('contains-function', 'cli', 'cli-function'),
            edge('implements-contract', 'increment-function', 'increment-post'),
            edge('implements-contract', 'cli-function', 'cli-post'),
            edge('uses-module', 'cli', 'compute'), edge('calls', 'cli-function', 'increment-function'),
            *[edge('addresses', node_id, 'increment-req') for node_id in
              ('cli', 'compute', 'increment-post', 'cli-post', 'increment-function', 'cli-function')],
        ],
    }
    proofs = {
        'version': 2, 'admission': 'rfl',
        'derivations': {'increment-step': 'rfl', 'increment-postcondition': 'fun h => Eq.symm h',
                        'cli-step': 'fun h => Eq.symm h', 'cli-postcondition': 'fun h => Eq.symm h',
                        'observable-increment': 'fun compute response => Eq.trans response (Eq.symm compute)'},
        'counterexamples': {'observable-increment': '⟨True.intro, True.intro, rfl, rfl, fun bad => Nat.noConfusion bad⟩'},
        'domains': {'observable-increment': {
            'covers': 'fun value admitted => True.intro',
            'reachable': {'natural-input': '⟨True.intro, True.intro⟩'},
            'total': {'natural-input': 'fun value admitted chosen => ⟨Nat.succ value, rfl, rfl, rfl⟩'},
        }},
    }
    model_path = 'knowledge/product-architecture/counter-model.json'
    proofs_path = 'knowledge/product-architecture/counter-proofs.json'
    write_json(scope / model_path, model)
    write_json(scope / proofs_path, proofs)
    return {'model': model_path, 'proofs': proofs_path, 'topology': topology(model)}


def seed(fixture, journal, product, scope, *, source='counter.py'):
    fixture.git(product, 'init', '-q', '-b', 'main')
    fixture.git(product, 'remote', 'add', 'origin', ORIGIN)
    write(product / '.gitignore', '__pycache__/\n')
    write(product / source, 'def increment(value):\n    return value\n')
    fixture.git(product, 'add', '.')
    fixture.git(product, 'commit', '-qm', 'Record the counter fixture baseline')
    baseline = fixture.git(product, 'rev-parse', 'HEAD')
    feature = node('counter-api', 'feature', title='Increment a counter', state='implemented')
    cap = node('counter-v1', 'capability', title='Counter v1', key='counter', version='1',
               commit=baseline, contract='0' * 64)
    nodes = [
        node(PROVIDER, 'product', title='Counter', repository=ORIGIN),
        node(CONSUMER, 'product', title='Counter reader', repository=ORIGIN + '-reader'),
        feature, cap,
        node('reader-report', 'feature', title='Read the result', state='implemented'),
        node('increment-requirement', 'requirement', entry='increment'),
        node('counter-contract', 'contract', title='Observed increment', path='knowledge/counter-contract.json'),
        node('increment-obligation', 'obligation', entry='increment-obligation'),
    ]
    edges = [
        edge('belongs-to', 'counter-api', PROVIDER),
        edge('belongs-to', 'counter-v1', PROVIDER),
        edge('provides', 'counter-api', 'counter-v1'),
        edge('belongs-to', 'reader-report', CONSUMER),
        edge('uses-runtime', 'reader-report', 'counter-v1'),
        edge('specifies', 'increment-requirement', 'counter-api'),
        edge('defines', 'increment-requirement', 'counter-contract'),
        edge('checked-by', 'counter-contract', 'increment-obligation'),
    ]
    edit = write_json(product.parent / 'product-graph.json',
                      {'version': 1, 'nodes': nodes, 'edges': edges})
    fixture.python(journal, DEPENDENCY, 'apply', edit)
    workflow = 3 if fixture.lean_binding else 2
    write_json(scope / 'knowledge/product-controls.json',
               {'version': 1, 'products': {PROVIDER: {'workflow': workflow, 'requiredChecks': ['test']}}})
    architecture = counter_architecture(fixture, journal, scope) if workflow == 3 else None
    if architecture and source != 'counter.py':
        from product_architecture import topology

        path = scope / architecture['model']
        model = json.loads(path.read_bytes())
        for item in model['nodes']:
            if 'locator' in item:
                item['locator']['path'] = source
        write_json(path, model)
        architecture['topology'] = topology(model)
    write(scope / 'knowledge/counter.md',
          '# Counter behavior\n\nA nonnegative input yields exactly the input plus one.\n')
    write_json(scope / 'knowledge/requirements.json', {'version': 1, 'entries': [
        {'id': 'increment', 'kind': 'requirement', 'document': 'knowledge/counter.md', 'sources': ['AI.md']},
        {'id': 'increment-obligation', 'kind': 'obligation', 'document': 'knowledge/counter.md',
         'dependsOn': ['increment']},
    ]})
    contract = write_json(scope / 'knowledge/counter-contract.json', {
        'version': 1, 'requirement': 'increment', 'obligation': 'increment-obligation',
        'observable': 'CLI result equals its nonnegative input plus one',
        'assumptions': '(declare-const x Int)\n(declare-const y Int)\n(assert (>= x 0))',
        'approved': '(= y (+ x 1))', 'witness': '(and (= x 0) (= y 1))',
    })
    decision = fixture.python(journal, LEDGER, 'decide', '-', 'Use a nonnegative integer input domain')
    decision_id = int(re.search(r'decision recorded: (\d+)', decision)[1])
    fixture.python(journal, TOOLS / 'save.py', 'Save the approved Counter baseline')
    if workflow == 3:
        write_json(journal.parent / 'local' / 'product-authority' / (scope.name + '.json'),
                   {'version': 1, 'commit': fixture.git(journal, 'rev-parse', 'HEAD')})
    return baseline, decision_id, digest(contract), architecture


def run(fixture, journal, project_id):
    scope = journal / 'projects' / project_id
    product = fixture.box.root / 'counter-product'
    product.mkdir()
    baseline, decision, contract_hash, architecture = seed(fixture, journal, product, scope)
    env = dict(fixture.env, AI_TOOL_RUNTIME_CONFIG=str(journal.parent / 'local/z3.json'))

    def cli(tool, *args):
        return json.loads(fixture.python(journal, tool, *args, env=env))

    def with_checkout(tool, *args):
        return cli(tool, *args, '--product-checkout', product)

    with_checkout(GATE, 'install', PROVIDER, '--check')
    with_checkout(GATE, 'install', PROVIDER)
    supervisor = TOOLS / 'architecture-supervisor.py'
    watcher = ()
    if architecture:
        observe = ('--journal', journal, '--project', project_id)
        deadline = monotonic() + 20
        while monotonic() < deadline:
            state = cli(supervisor, 'status', *observe)
            if state['watcherPid']:
                watcher = state['watcherPid']
                break
            sleep(0.2)
        expect(bool(watcher), 'Workflow 3 did not enable its host supervisor')
    expect(with_checkout(GATE, 'audit')['bound'], 'Product hooks are not bound')
    implementation = (
        'import sys\n\n'
        'def increment(value):\n    return value + 1\n\n'
        'if __name__ == "__main__":\n    print(increment(int(sys.argv[1])))\n'
    )
    # Keep the draft on a separate ref and start the checked implementation on its original base.
    branch = fixture.git(product, 'branch', '--show-current')
    fixture.git(product, 'switch', '-qc', 'local-checkpoint')
    write(product / 'counter.py', implementation)
    fixture.git(product, 'add', 'counter.py')
    fixture.git(product, 'commit', '-qm', 'Save progress before proving the plan')
    checkpoint = fixture.git(product, 'rev-parse', 'HEAD')
    expect(checkpoint != baseline and fixture.git(product, 'show', 'HEAD:counter.py') == implementation.strip(),
           'Native git commit did not preserve the draft')
    fixture.git(product, 'switch', '-q', branch)

    started = with_checkout(DEVELOP, 'start', PROVIDER, 'Increment the counter',
                            '--max-chars', '48000')
    expect(started['checkout']['commit'] == baseline, 'Wrong product baseline')
    additions = [
        edge('belongs-to', 'counter-v2', PROVIDER),
        edge('provides', 'counter-api', 'counter-v2'),
        edge('supersedes', 'counter-v2', 'counter-v1'),
    ]
    candidate = write(scope / 'knowledge/counter-candidate.smt2', '(>= y x)\n')
    write(scope / 'knowledge/counter-negative.smt2', '(>= y x)\n')
    plan = write_json(scope / f'knowledge/product-plans/{PLAN_ID}.json', {
        'version': 3 if architecture else 2, 'id': PLAN_ID, 'product': PROVIDER, 'summary': 'Increment a counter',
        'features': ['counter-api'], 'decisions': [decision], 'requirements': ['increment'],
        'impact': {'nodes': [{'id': 'counter-v2', 'kind': 'capability'}], 'edges': additions, 'removeEdges': []},
        'models': [{'obligation': 'increment-obligation', 'contract': 'knowledge/counter-contract.json',
                    'candidate': 'knowledge/counter-candidate.smt2', 'negative': 'knowledge/counter-negative.smt2',
                    'evidence': []}],
        'productAcceptance': ACCEPTANCE,
        **({'architecture': architecture} if architecture else {}),
    })
    settings_path = journal.parent / 'local/paths.json'
    original_settings = settings_path.read_bytes()
    try:
        settings = json.loads(original_settings)
        write_json(settings_path, {**settings, 'formalVerification': 'off'})
        refused(fixture, journal, 'Formal verification is off', sys.executable, journal / DEVELOP, 'plan', plan,
                '--product-checkout', product, env=env)
    finally:
        settings_path.write_bytes(original_settings)
    refused(fixture, journal, 'weaker', sys.executable, journal / DEVELOP, 'plan', plan,
            '--product-checkout', product, env=env)
    write(candidate, '(= y (+ x 1))\n')
    if architecture:
        requirement = scope / 'knowledge/counter.md'
        original = requirement.read_bytes()
        write(requirement, '# Counter behavior\n\nAlways return zero.\n')
        fixture.git(journal, 'add', requirement)
        requirement.write_bytes(original)
        try:
            refused(fixture, journal, 'Git baseline input changed in the index', sys.executable, journal / DEVELOP,
                    'plan', plan, '--product-checkout', product, env=env)
        finally:
            fixture.git(journal, 'add', requirement)
        submitted = scope / architecture['proofs']
        valid = submitted.read_bytes()
        invalid = json.loads(valid)
        invalid['derivations']['observable-increment'] = 'fun compute response => compute'
        write_json(submitted, invalid)
        try:
            refused(fixture, journal, 'Lean rejected', sys.executable, journal / DEVELOP, 'plan', plan,
                    '--product-checkout', product, env=env)
        finally:
            submitted.write_bytes(valid)
    proof = with_checkout(DEVELOP, 'plan', plan)
    expect(proof['status'] == 'proved' and proof['checks'][0]['candidate']['status'] == 'covers'
           and proof['checks'][0]['negative']['status'] == 'weaker', 'Product model did not pass real Z3 checks')
    if architecture:
        receipt = json.loads(plan.with_suffix('.receipt.json').read_bytes())
        expect(receipt['inputs']['requirementsCommit'] == fixture.git(journal, 'rev-parse', 'HEAD'),
               'Workflow 3 did not record the approved journal Git commit')

    write(product / 'counter.py', implementation)
    write(product / 'test_counter.py',
          'import unittest\nfrom counter import increment\n\n'
          'class CounterTest(unittest.TestCase):\n'
          '    def test_increment(self):\n        self.assertEqual([increment(n) for n in range(10)], '
          'list(range(1, 11)))\n')
    fixture.git(product, 'add', 'counter.py', 'test_counter.py')
    refused(fixture, journal, 'graph', sys.executable, journal / GATE, 'check-staged',
            '--product-checkout', product, env=env)
    fragment = with_checkout(DEVELOP, 'graph')['sourceGraph']
    fixture.git(product, 'add', '--', fragment)
    checked = with_checkout(GATE, 'check-staged')
    fixture.git(product, 'commit', '-qm', 'Implement the proven counter design')
    commit = fixture.git(product, 'rev-parse', 'HEAD')
    expect(checked['tree'] == fixture.git(product, 'rev-parse', 'HEAD^{tree}'),
           'The explicitly checked tree differs from the implementation commit')
    runner_path = 'knowledge/product-evidence/implementation.json'
    acceptance_path = 'knowledge/product-evidence/acceptance.json'
    invocation = ['--product', PROVIDER, '--product-checkout', product, '--after-test', runner_path,
                  '--evidence', acceptance_path, '--', sys.executable, '-c',
                  'import subprocess, sys; '
                  'answer = subprocess.check_output([sys.executable, "counter.py", "0"], text=True); '
                  'assert answer.strip() == "1", answer; print(answer.strip())']
    refused(fixture, journal, 'Missing project evidence', sys.executable, journal / DEVELOP, 'acceptance',
            *invocation, env=env)
    tests = cli(DEVELOP, 'test', '--product', PROVIDER, '--product-checkout', product,
                '--evidence', runner_path, '--', sys.executable, '-m', 'unittest', 'test_counter')
    expect(tests['status'] == 'passed' and tests['execution']['commit'] == commit, 'Tests were not run on the commit')
    acceptance = cli(DEVELOP, 'acceptance', *invocation)
    answer = Path(acceptance['stdout']).read_text(encoding='utf-8').strip()
    expect(acceptance['status'] == 'passed' and answer == '1',
           'Product CLI acceptance did not meet the criterion')
    record = write_json(scope / f'knowledge/product-changes/{PLAN_ID}.json', {
        'version': 3, 'id': PLAN_ID, 'product': PROVIDER, 'summary': 'Increment a counter',
        'features': ['counter-api'], 'commit': commit, 'plan': proof['plan'],
        'checks': [{'method': 'test', 'outcome': 'passed', 'evidence': [runner_path],
                    'evidenceSha256': tests['evidenceSha256'], 'execution': tests['execution']}],
        'graph': {'version': 1, 'nodes': [node('counter-v2', 'capability', title='Counter v2',
                  key='counter', version='2', commit=commit, contract=contract_hash)], 'edges': additions},
        'productAcceptance': {**ACCEPTANCE, 'status': 'passed', 'commit': commit,
                              'reason': 'The installed CLI returned the expected integer',
                              'artifactSha256': digest(product / 'counter.py'),
                              'environment': {'python': sys.version.split()[0]}, 'authority': 'Local fixture',
                              'executionReceipt': acceptance_path, 'evidence': acceptance['evidenceSha256']},
    })

    def delivery_requires_saved():
        refused(fixture, journal, 'journal', sys.executable, journal / GATE, 'verify', commit,
                '--base', baseline, '--product', PROVIDER, '--product-checkout', product, env=env)

    delivery_requires_saved()
    registered = with_checkout(DEVELOP, 'finish', record)
    expect(any(row['product'] == CONSUMER for row in registered['consumers']), 'Consumer impact was lost')
    delivery_requires_saved()
    fixture.python(journal, TOOLS / 'save.py', 'Save tested product and coordinating graph', env=env)
    verified = with_checkout(GATE, 'verify', commit, '--base', baseline, '--product', PROVIDER)
    consumer = cli(DEVELOP, 'start', CONSUMER, 'Review changed counter dependency',
                   '--max-chars', '48000')
    impact = {'product': CONSUMER, 'feature': 'reader-report', 'role': 'uses-runtime',
              'previous': 'counter-v1', 'candidate': 'counter-v2'}
    incoming = consumer['incomingChanges']
    expect(impact in registered['consumers'] and len(incoming) == 1
           and incoming[0]['status'] == 'review-required' and incoming[0]['candidate']['id'] == 'counter-v2',
           'The actual consumer start did not see the new provider')
    expect(consumer['dependencies'][0]['pin']['id'] == 'counter-v1',
           'The consumer lost its prior pinned version')
    fixture.pass_step('enrolled-product-workflow', base=baseline, productCommit=commit, localCheckpoint=checkpoint,
                      journalCommit=fixture.git(journal, 'rev-parse', 'HEAD'),
                      dolt=fixture.pinned_dolt(journal, project_id), proof=proof['checks'], tests=tests['execution'],
                      acceptance=answer, graphFragment=fragment, consumerImpact=impact, delivery=verified)
    if architecture:
        path = scope / proof['plan']['receipt']
        saved_proof = json.loads(path.read_bytes())
        native = saved_proof['architecture']
        expect(native['method'] == 'lean-kernel' and native['compositions'] == ['observable-increment'],
               'The phased workflow is missing the composed Lean proof')
        expect(native['negativeControls'] == ['observable-increment'], 'The partial design was not distinguished')
        expect(json.loads((product / fragment).read_bytes())['architecture'] == architecture['topology'],
               'The implementation graph does not include the checked architecture')
        state = cli(supervisor, 'scan', *observe)
        observed = state['products'][0]
        passed = {entry['step'] for entry in observed['events'] if entry['outcome'] == 'passed'}
        expect(state['watcherPid'] == watcher and not observed['observation']['findings'],
               f'The supervisor did not confirm the exact completed working copy: {observed}')
        expect({'start', 'plan', 'commit-gate', 'test', 'acceptance', 'graph', 'saved'} <= passed,
               f'The supervisor lost required events: {passed}')
        fixture.pass_step('workflow-3-native-lean', lean=native, ticket=tests['resourceTicket'],
                          supervisorSteps=sorted(passed))
