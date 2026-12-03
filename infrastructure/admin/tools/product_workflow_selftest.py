"""Exercise an enrolled product and its consumer through the installed package CLI."""

from hashlib import sha256
import json
from pathlib import Path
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


def seed(fixture, journal, product, scope):
    fixture.git(product, 'init', '-q', '-b', 'main')
    fixture.git(product, 'remote', 'add', 'origin', ORIGIN)
    write(product / '.gitignore', '__pycache__/\n')
    write(product / 'counter.py', 'def increment(value):\n    return value\n')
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
    write_json(scope / 'knowledge/product-controls.json',
               {'version': 1, 'products': {PROVIDER: {'workflow': 2, 'requiredChecks': ['test']}}})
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
    return baseline, decision_id, digest(contract)


def run(fixture, journal, project_id):
    scope = journal / 'projects' / project_id
    product = fixture.box.root / 'counter-product'
    product.mkdir()
    baseline, decision, contract_hash = seed(fixture, journal, product, scope)
    env = dict(fixture.env, AI_TOOL_RUNTIME_CONFIG=str(journal.parent / 'local/z3.json'))

    def cli(tool, *args):
        return json.loads(fixture.python(journal, tool, *args, env=env))

    def with_checkout(tool, *args):
        return cli(tool, *args, '--product-checkout', product)

    with_checkout(GATE, 'install', PROVIDER, '--check')
    with_checkout(GATE, 'install', PROVIDER)
    expect(with_checkout(GATE, 'audit')['bound'], 'Product hooks are not bound')
    implementation = (
        'import sys\n\n'
        'def increment(value):\n    return value + 1\n\n'
        'if __name__ == "__main__":\n    print(increment(int(sys.argv[1])))\n'
    )
    # Try ordinary Git before start, leaving the worktree clean for the real plan.
    write(product / 'counter.py', implementation)
    fixture.git(product, 'add', 'counter.py')
    refused(fixture, product, 'plan', 'git', 'commit', '-m', 'Attempt with no plan')
    fixture.git(product, 'restore', '--source=HEAD', '--staged', '--worktree', '--', 'counter.py')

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
        'version': 2, 'id': PLAN_ID, 'product': PROVIDER, 'summary': 'Increment a counter',
        'features': ['counter-api'], 'decisions': [decision], 'requirements': ['increment'],
        'impact': {'nodes': [{'id': 'counter-v2', 'kind': 'capability'}], 'edges': additions, 'removeEdges': []},
        'models': [{'obligation': 'increment-obligation', 'contract': 'knowledge/counter-contract.json',
                    'candidate': 'knowledge/counter-candidate.smt2', 'negative': 'knowledge/counter-negative.smt2',
                    'evidence': []}],
        'productAcceptance': ACCEPTANCE,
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
    proof = with_checkout(DEVELOP, 'plan', plan)
    expect(proof['status'] == 'proved' and proof['checks'][0]['candidate']['status'] == 'covers'
           and proof['checks'][0]['negative']['status'] == 'weaker', 'Product model did not pass real Z3 checks')

    write(product / 'counter.py', implementation)
    write(product / 'test_counter.py',
          'import unittest\nfrom counter import increment\n\n'
          'class CounterTest(unittest.TestCase):\n'
          '    def test_increment(self):\n        self.assertEqual([increment(n) for n in range(10)], '
          'list(range(1, 11)))\n')
    fixture.git(product, 'add', 'counter.py', 'test_counter.py')
    refused(fixture, product, 'graph', 'git', 'commit', '-m', 'Attempt with no graph fragment')
    fragment = with_checkout(DEVELOP, 'graph')['sourceGraph']
    fixture.git(product, 'add', '--', fragment)
    fixture.git(product, 'commit', '-qm', 'Implement the proven counter design')
    commit = fixture.git(product, 'rev-parse', 'HEAD')
    runner_path = 'knowledge/product-evidence/implementation.json'
    tests = cli(DEVELOP, 'test', '--product', PROVIDER, '--product-checkout', product,
                '--evidence', runner_path, '--', sys.executable, '-m', 'unittest', 'test_counter')
    expect(tests['status'] == 'passed' and tests['execution']['commit'] == commit, 'Tests were not run on the commit')
    answer = fixture.checked(product, sys.executable, 'counter.py', '0')
    expect(answer == '1', 'Product CLI acceptance did not meet the criterion')
    acceptance_path = 'knowledge/product-evidence/cli.txt'
    evidence = write(scope / acceptance_path, f'> python counter.py 0\n{answer}\n')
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
                              'evidence': {acceptance_path: digest(evidence)}},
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
    fixture.pass_step('enrolled-product-workflow', base=baseline, productCommit=commit,
                      journalCommit=fixture.git(journal, 'rev-parse', 'HEAD'),
                      dolt=fixture.pinned_dolt(journal, project_id), proof=proof['checks'], tests=tests['execution'],
                      acceptance=answer, graphFragment=fragment, consumerImpact=impact, delivery=verified)
