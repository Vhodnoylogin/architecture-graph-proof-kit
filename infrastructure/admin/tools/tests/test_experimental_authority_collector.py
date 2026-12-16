"""Real Git/Dolt journal with simulated supervisor starts; admission stays disabled."""
import json
import os
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from temp_support import LongPathTemporaryDirectory

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import cycle_supervisor as supervisor
from dolt_project import ProjectStore, mark
from dolt_runtime import binary
import experimental_authority_collector as collector
import experimental_authority_history as history
import experimental_decision_task as decision_task
from dolt_session import DoltSession
from save_lock import SaveLock
import product_plan
import scoped_save

sys.path.insert(0, str(REPO / 'infrastructure/admin/tools'))
import decision_store
import ledger

DOLT = os.environ.get('DOLT_TEST_BINARY') or binary(REPO.parent / 'local')
THREAD = '00000000-0000-0000-0000-000000000001'
SESSION_A = '00000000-0000-0000-0000-000000000002'
SESSION_B = '00000000-0000-0000-0000-000000000003'
MESSAGE = 'msg_00000000-0000-0000-0000-000000000004'


@unittest.skipUnless(DOLT, 'install the pinned Dolt executable to test authority collection')
class AuthorityCollectorTests(unittest.TestCase):
    def git(self, repo, *args):
        return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True,
                              text=True, encoding='utf8', timeout=30).stdout.strip()

    def write(self, name, value):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding='utf8', newline='\n')

    def setUp(self):
        self.root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='ac-'))).resolve()
        self.repo = self.root / 'workspace' / 'checkout'
        self.repo.mkdir(parents=True)
        self.git(self.repo, 'init', '-q', '-b', 'projects/demo')
        self.git(self.repo, 'config', 'user.name', 'Fixture')
        self.git(self.repo, 'config', 'user.email', 'fixture@local')
        self.git(self.repo, 'config', 'core.autocrlf', 'false')
        mark(self.repo / 'projects/demo', direct=True)
        self.manifest = 'projects/demo/knowledge/requirements.json'
        self.rule = 'projects/demo/knowledge/rule.md'
        self.requirements = {'version': 1, 'entries': [
            {'id': 'owner-rule', 'kind': 'requirement', 'document': 'knowledge/rule.md'}]}
        self.write(self.manifest, json.dumps(self.requirements))

        self.write(self.rule, 'Owner rule\n')
        self.git(self.repo, 'add', '.')
        self.git(self.repo, 'commit', '-qm', 'Initial')
        self.runtime_patch = self.enterContext(patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)))
        store = ProjectStore(self.repo, 'demo')
        store.bootstrap()
        store.write_pointer(store.native.head())
        self.git(self.repo, 'add', '.')
        self.git(self.repo, 'commit', '-qm', 'Owner baseline')
        pin = self.git(self.repo, 'rev-parse', 'HEAD')
        settings = self.repo.parent / 'local/product-authority/demo.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'version': 1, 'commit': pin}))

        self.host = self.root / 'host'
        self.enterContext(patch.object(supervisor, 'host_state', return_value=self.host))
        supervisor.enable(self.repo, 'demo')
        self.products = {}
        pairs = [('billing', SESSION_A), ('bridge', SESSION_B)] + [
            (f'product-{index}', f'00000000-0000-0000-0000-{index + 10:012x}') for index in range(3)]
        for product, session in pairs:
            checkout = self.root / product
            checkout.mkdir()
            self.git(checkout, 'init', '-q')
            self.git(checkout, 'config', 'user.name', 'Fixture')
            self.git(checkout, 'config', 'user.email', 'fixture@local')
            self.git(checkout, 'commit', '--allow-empty', '-qm', 'Product')
            head = self.git(checkout, 'rev-parse', 'HEAD')
            supervisor.register(self.repo, 'demo', product, checkout, head, True)
            target = supervisor._target(self.repo, 'demo', product, checkout)
            with supervisor.database() as db:
                supervisor._record(db, target, 'coordinator', 'start', 'passed', head, None, None,
                                   session_id=session)
            self.products[product] = (checkout, session)
            plan = {'version': 1, 'id': 'plan-' + product, 'product': product, 'summary': 'Fixture',
                    'features': ['feature'], 'decisions': [1], 'requirements': ['owner-rule'],
                    'impact': {'nodes': [], 'edges': [], 'removeEdges': []},
                    'models': [{'obligation': 'obligation', 'contract': 'knowledge/contracts/' + product + '.json',
                                'candidate': 'knowledge/models/' + product + '.smt2',
                                'negative': 'knowledge/models/' + product + '-negative.smt2', 'evidence': []}]}
            self.write('projects/demo/knowledge/product-plans/plan-' + product + '.json', json.dumps(plan))
            self.write('projects/demo/knowledge/contracts/' + product + '.json', '{}')
            self.write('projects/demo/knowledge/models/' + product + '.smt2', '(check-sat)')
            self.write('projects/demo/knowledge/models/' + product + '-negative.smt2', '(check-sat)')
        self.sessions = self.root / 'sessions'
        file = self.sessions / '2026/12/10' / f'rollout-test-{THREAD}.jsonl'
        file.parent.mkdir(parents=True)
        rows = [{'type': 'session_meta', 'payload': {'id': THREAD, 'session_id': THREAD}},
                {'type': 'response_item', 'payload': {'type': 'message', 'id': MESSAGE, 'role': 'user',
                    'content': [{'type': 'input_text', 'text': 'Work on both products.'}],
                    'internal_chat_message_metadata_passthrough': {'content_item_kinds': ['user.text'],
                        'content_item_metadata': [{'provenance': {'type': 'user'}}]}}},
                {'type': 'response_item', 'payload': {'type': 'message',
                    'id': 'msg_00000000-0000-0000-0000-000000000005', 'role': 'user',
                    'content': [{'type': 'input_text', 'text': 'The primary model prepares the plan.'}],
                    'internal_chat_message_metadata_passthrough': {'content_item_kinds': ['user.text'],
                        'content_item_metadata': [{'provenance': {'type': 'user'}}]}}}]
        file.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')
        self.source = {'thread': THREAD, 'message': MESSAGE, 'quote': 'both products'}
        self.decision = {'origin': 'owner', 'text': 'both products'}

        # This disposable fixture does not install or trust desktop hooks. Supervisor
        # event recording is real; only the preinstalled checkout binding is simulated.
        def product_binding(repo, project, targets, product, checkout):
            selected = [item for item in targets if item['product'] == product and item['checkout'] == str(checkout)]
            if len(selected) != 1:
                raise ValueError('Wrong product binding')
            return selected[0]
        self.enterContext(patch.object(collector.bootstrap, '_product', side_effect=product_binding))

    def collect(self, product, **overrides):
        checkout, session = self.products[product]
        args = {'session': session, 'product': product, 'checkout': checkout, 'plan_id': 'plan-' + product,
                'sessions': self.sessions, 'source': self.source, 'decision': self.decision}
        args.update(overrides)
        return collector.collect(self.repo, 'demo', **args)

    def test_separate_owner_and_technical_snapshots_are_not_owner_approval(self):
        """The old admission rejects new files even when the owner baseline survives.

        This compares existing primitives only. It does not enable a new route,
        authenticate semantic authorization, or substitute for a W4 proof.
        """
        initial = self.collect('billing')
        owner = initial['ownerBaseline']['commit']
        self.requirements['entries'].append({
            'id': 'obligation', 'kind': 'obligation', 'document': 'knowledge/new-obligation.md',
            'dependsOn': ['owner-rule'],
        })
        self.write(self.manifest, json.dumps(self.requirements))
        self.write('projects/demo/knowledge/new-obligation.md', 'Agent technical obligation\n')
        model = 'projects/demo/knowledge/product-architecture/billing-model.json'
        self.write(model, '{}')
        contract = 'projects/demo/knowledge/contracts/billing.json'
        self.git(self.repo, 'add', '--', self.manifest,
                 'projects/demo/knowledge/new-obligation.md', model, contract)
        self.git(self.repo, 'commit', '-qm', 'Save agent technical inputs')
        technical = self.git(self.repo, 'rev-parse', 'HEAD')
        self.assertNotEqual(owner, technical)
        after = self.collect('billing')
        self.assertEqual(after['ownerBaseline']['commit'], owner)
        self.assertEqual(after['ownerBaseline']['preservation']['ownerBaselineSha256'],
                         initial['ownerBaseline']['preservation']['ownerBaselineSha256'])
        self.assertEqual(after['ownerBaseline']['preservation']['newEntriesByView']['commit'], ['obligation'])

        plan = {'architecture': {'model': 'knowledge/product-architecture/billing-model.json'},
                'models': [{'contract': 'knowledge/contracts/billing.json', 'obligation': 'obligation'}]}
        files = [self.manifest, self.rule, 'projects/demo/knowledge/new-obligation.md', model, contract]
        hashes = {name: sha256((self.repo / name).read_bytes()).hexdigest() for name in files}
        with self.assertRaisesRegex(ValueError, 'Missing or non-regular Git input|Owner-approved Git baseline input changed'):
            product_plan._verify_pinned_inputs(self.repo, 'demo', technical, owner, plan, hashes)
        product_plan._verify_pinned_inputs(self.repo, 'demo', technical, technical, plan, hashes,
                                          current=technical, primary=True)
        self.write(self.rule, 'Tampered original owner instruction\n')
        with self.assertRaisesRegex(ValueError, 'owner baseline file changed'):
            self.collect('billing')

    def test_independent_product_bindings(self):
        first = self.collect('billing')
        second = self.collect('bridge')
        independent = [first, second, *(self.collect(f'product-{index}') for index in range(3))]
        self.assertEqual(len({record['binding']['bindingSha256'] for record in independent}), 5)

    def test_supporting_quote_adds_one_binding(self):
        extra_source = {'thread': THREAD, 'message': 'msg_00000000-0000-0000-0000-000000000005',
                        'quote': 'primary model prepares the plan'}
        multi = self.collect('billing', source=[self.source, extra_source])
        self.assertEqual(len(multi['supportingBindings']), 1)

    def test_owner_baseline_shared_between_products(self):
        first = self.collect('billing')
        second = self.collect('bridge')
        self.assertEqual(first['ownerBaseline'], second['ownerBaseline'])

    def test_collect_is_repeatable(self):
        first = self.collect('billing')
        self.assertEqual(first, self.collect('billing'))

    def test_reject_wrong_session(self):
        with self.assertRaisesRegex(ValueError, 'Start this product'):
            self.collect('billing', session=SESSION_B)

    def test_reject_different_plan_product(self):
        with self.assertRaisesRegex(ValueError, 'different product'):
            self.collect('billing', plan_id='plan-bridge')

    def test_reject_missing_source(self):
        with self.assertRaisesRegex(ValueError, 'source user message'):
            self.collect('billing', source={**self.source, 'message': 'msg_00000000-0000-0000-0000-000000000099'})

    def test_technical_inputs_change_collected_record(self):
        extended = {'version': 1, 'entries': self.requirements['entries'] + [
            {'id': 'model-assumption', 'kind': 'assumption', 'document': 'knowledge/new-domain.md'},
            {'id': 'model-root', 'kind': 'requirement', 'document': 'knowledge/new-root.md',
             'dependsOn': ['model-assumption']}]}
        self.write('projects/demo/knowledge/new-domain.md', 'Original assumption\n')
        self.write('projects/demo/knowledge/new-root.md', 'Original model root\n')
        self.write(self.manifest, json.dumps(extended))
        new_record = self.collect('billing')
        for name in ('new-domain.md', 'new-root.md'):
            path = 'projects/demo/knowledge/' + name
            original = (self.repo / path).read_text(encoding='utf8')
            self.write(path, 'Modified technical material\n')
            self.assertNotEqual(new_record, self.collect('billing'))
            self.write(path, original)
        self.write(self.manifest, json.dumps(self.requirements))

    def test_index_rejects_deleted(self):
        # A deleted tracked owner path must not fall back to package bytes.
        for path in (self.rule, self.manifest):
            self.git(self.repo, 'update-index', '--force-remove', '--', path)
            with self.assertRaisesRegex(ValueError, 'deleted from the Git index'):
                collector._index_blob(self.repo, path, package=b'projected package bytes')
            self.git(self.repo, 'reset', '-q', 'HEAD', '--', path)

    def test_index_rejects_mode(self):
        self.git(self.repo, 'update-index', '--chmod=+x', '--', self.rule)
        with self.assertRaisesRegex(ValueError, 'mode or tracked identity changed'):
            collector._index_blob(self.repo, self.rule, package=None)
        self.git(self.repo, 'reset', '-q', 'HEAD', '--', self.rule)

    def test_index_rejects_unmerged(self):
        blob = self.git(self.repo, 'rev-parse', 'HEAD:' + self.rule)
        self.git(self.repo, 'update-index', '--force-remove', '--', self.rule)
        entries = ''.join(f'100644 {blob} {stage}\t{self.rule}\n' for stage in (1, 2))
        subprocess.run(['git', '-C', str(self.repo), 'update-index', '--index-info'],
                       input=entries.encode('utf8'), capture_output=True, check=True)
        with self.assertRaisesRegex(ValueError, 'unmerged index entries'):
            collector._index_blob(self.repo, self.rule, package=b'projected package bytes')
        self.git(self.repo, 'reset', '-q', 'HEAD', '--', self.rule)

    def test_index_rejects_oversize(self):
        huge = self.root / 'large-owner-input.bin'
        huge.write_bytes(b'x' * (1024 * 1024 + 1))
        oversized = self.git(self.repo, 'hash-object', '-w', str(huge))
        self.git(self.repo, 'update-index', '--cacheinfo', f'100644,{oversized},{self.rule}')
        with self.assertRaisesRegex(ValueError, 'exceeds 1 MiB'):
            collector._index_blob(self.repo, self.rule, package=None)
        self.git(self.repo, 'reset', '-q', 'HEAD', '--', self.rule)

    def test_owner_rule_checks_index_and_worktree(self):
        first = self.collect('billing')
        self.write(self.rule, 'changed owner rule\n')
        with self.assertRaisesRegex(ValueError, 'owner baseline file changed'):
            self.collect('billing')
        self.git(self.repo, 'add', '--', self.rule)
        self.write(self.rule, 'Owner rule\n')
        with self.assertRaisesRegex(ValueError, 'owner baseline file changed'):
            self.collect('billing')
        self.git(self.repo, 'reset', '-q', 'HEAD', '--', self.rule)
        self.assertEqual(first, self.collect('billing'))

    def test_decision_quote_hash(self):
        first = self.collect('billing')
        self.assertEqual(first['decision']['textSha256'], sha256(b'both products').hexdigest())

    def test_record_decision_scoped_retry(self):
        foreign = 'projects/demo/knowledge/foreign-draft.md'
        self.write(foreign, 'Another chat draft\n')
        store = ProjectStore(self.repo, 'demo')
        args = {'session': SESSION_A, 'product': 'billing', 'checkout': self.products['billing'][0],
                'sessions': self.sessions, 'source': self.source, 'task_id': 'plan-billing', 'task_text': 'Fixture'}
        with patch.object(ledger, 'P', type('LocalPaths', (), {'local': store.local})()), \
                patch.object(decision_task, 'verify_projection'):
            with self.assertRaisesRegex(ValueError, 'source user message'):
                decision_task.record(self.repo, 'demo', **{**args, 'source': {**self.source,
                    'message': 'msg_00000000-0000-0000-0000-000000000099'}})
            store.native._run('sql', script="INSERT INTO journal (id, subject) VALUES (937, 'other chat');")
            with self.assertRaisesRegex(ValueError, 'Other working Dolt rows'):
                decision_task.record(self.repo, 'demo', **args)
            self.assertEqual(store.native.working_snapshot()['journal'][0]['subject'], 'other chat')
            store.native._run('sql', script='DELETE FROM journal WHERE id=937;')
            recorded = decision_task.record(self.repo, 'demo', **args)
            self.assertFalse(recorded['reused'])
            retry = decision_task.record(self.repo, 'demo', **args)
            self.assertTrue(retry['reused'])
            self.assertEqual(retry['decisionId'], recorded['decisionId'])
        self.assertEqual(recorded['decisionId'], 1)
        plan = product_plan.read_plan(self.repo, 'demo',
                                      self.repo / 'projects/demo/knowledge/product-plans/plan-billing.json')
        saved = store.point_at('HEAD')
        self.assertEqual(set(product_plan._decision_inputs(plan, store.native.snapshot(saved),
                                                           store.native.working_snapshot())), {'1'})
        self.assertEqual((self.repo / foreign).read_text(encoding='utf8'), 'Another chat draft\n')

    def test_archived_receipts_keep_their_technical_revision(self):
        first = self.collect('billing')
        second = self.collect('bridge')
        extra_source = {'thread': THREAD, 'message': 'msg_00000000-0000-0000-0000-000000000005',
                        'quote': 'primary model prepares the plan'}
        multi = self.collect('billing', source=[self.source, extra_source])
        receipts = []
        for product, record in (('billing', first), ('bridge', second), ('multi', multi)):
            name = 'projects/demo/knowledge/product-evidence/authority-' + product + '.json'
            self.write(name, json.dumps(record))
            receipts.append(name)
        paths = sorted(set(receipts + list(first['technicalInputs']) + list(second['technicalInputs'])))
        self.git(self.repo, 'add', '--', *paths)
        self.git(self.repo, 'commit', '-qm', 'Archive task evidence')
        archived = self.git(self.repo, 'rev-parse', 'HEAD')
        for path in receipts[:2]:
            replay = history.verify(self.repo, 'demo', archived, path, sessions=self.sessions, quote='both products')
            self.assertEqual(replay['status'], 'integrity-checked')
            self.assertFalse(replay['admission'])
        self.assertFalse(history.verify(self.repo, 'demo', archived, receipts[2], sessions=self.sessions,
                                         quote='both products',
                                         supporting_quotes=['primary model prepares the plan'])['admission'])
        with self.assertRaisesRegex(ValueError, 'every supporting source quote'):
            history.verify(self.repo, 'demo', archived, receipts[2], sessions=self.sessions, quote='both products')
        with self.assertRaisesRegex(ValueError, 'quote is absent'):
            history.verify(self.repo, 'demo', archived, receipts[0], sessions=self.sessions, quote='other quote')
        changed = 'projects/demo/knowledge/models/billing.smt2'
        self.write(changed, '(assert false)')
        self.git(self.repo, 'add', '--', changed)
        self.git(self.repo, 'commit', '-qm', 'Modify later technical input')
        with self.assertRaisesRegex(ValueError, 'technical input changed'):
            history.verify(self.repo, 'demo', 'HEAD', receipts[0], sessions=self.sessions, quote='both products')
        self.assertEqual(history.verify(self.repo, 'demo', archived, receipts[0], sessions=self.sessions,
                                        quote='both products')['status'], 'integrity-checked')


if __name__ == '__main__':
    unittest.main()
