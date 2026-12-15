"""Session isolation and bounded, lossless start delivery."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy' / 'tools'))
import context_delivery as delivery
import cycle_supervisor as supervisor


class ContextDeliveryTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': root}))
        self.target, self.session, self.revision = 'target', 'session', 'a' * 40
        self.document = {'context': {'complete': True, 'required': {'maps': [
            {'path': 'AI.md', 'text': 'ограничения 🧭\n' * 900},
            {'path': 'project/AI.md', 'text': 'правила\n' * 900}],
            'accepted_decisions': [{'text': 'retain data'}]}},
            'checkout': {'commit': self.revision}, 'graph': ['node'] * 1000}

    def start(self):
        token = delivery.begin(self.target, self.session)
        return delivery.store(self.target, self.session, token, self.revision, self.document)

    def test_read_all_pages_reconstructs_exact_document_and_requires_confirmation(self):
        page = self.start()
        self.assertGreater(page['pages'], 3)
        parts = [page['text']]
        with self.assertRaisesRegex(ValueError, 'confirm every'):
            delivery.require_confirmed(self.target, self.session, self.revision)
        while page['page'] + 1 < page['pages']:
            self.assertLessEqual(len(json.dumps(page, ensure_ascii=True)), 5200)
            page = delivery.page(self.target, self.session, page['delivery'], page['page'] + 1, page['pageSha256'])
            parts.append(page['text'])
        text = ''.join(parts)
        self.assertEqual(json.loads(text), self.document)
        self.assertEqual(delivery.digest(text), page['resultSha256'])
        delivery.confirm(self.target, self.session, page['delivery'], page['pageSha256'])
        self.assertEqual(delivery.confirm(self.target, self.session, page['delivery'], page['pageSha256'])['status'], 'confirmed')
        with self.assertRaisesRegex(ValueError, 'final page hash'):
            delivery.confirm(self.target, self.session, page['delivery'], 'wrong')
        delivery.require_confirmed(self.target, self.session, self.revision)
        with self.assertRaisesRegex(ValueError, 'current revision'):
            delivery.require_confirmed(self.target, self.session, 'b' * 40)

    def test_order_previous_hash_session_and_target_are_enforced(self):
        page = self.start(); token = page['delivery']
        with self.assertRaisesRegex(ValueError, 'order'):
            delivery.page(self.target, self.session, token, 2, page['pageSha256'])
        with self.assertRaisesRegex(ValueError, 'previous page hash'):
            delivery.page(self.target, self.session, token, 1, 'bad')
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            delivery.page(self.target, 'other', token, 1, page['pageSha256'])
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            delivery.page('other', self.session, token, 1, page['pageSha256'])
        with self.assertRaisesRegex(ValueError, 'every page'):
            delivery.confirm(self.target, self.session, token, page['pageSha256'])
        self.assertEqual(delivery.page(self.target, self.session, token, 0, '')['text'], page['text'])

    def test_new_start_revokes_prior_delivery_and_concurrent_start_cannot_overwrite(self):
        old = delivery.begin(self.target, self.session)
        newer = delivery.begin(self.target, self.session)
        with self.assertRaisesRegex(ValueError, 'newer start'):
            delivery.store(self.target, self.session, old, self.revision, self.document)
        delivery.store(self.target, self.session, newer, self.revision, self.document)
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            delivery.page(self.target, self.session, old, 0, '')

    def test_start_guard_prevents_late_marker_in_both_orders(self):
        first = delivery.begin(self.target, self.session)
        with delivery.start_guard(self.target, self.session, first):
            pass
        second = delivery.begin(self.target, self.session)
        with self.assertRaisesRegex(ValueError, 'newer start'):
            with delivery.start_guard(self.target, self.session, first):
                self.fail('stale start must not record a marker')
        with delivery.start_guard(self.target, self.session, second):
            pass

    def test_plan_finished_after_new_start_cannot_admit_its_old_context(self):
        page = self.start()
        while page['page'] + 1 < page['pages']:
            page = delivery.page(self.target, self.session, page['delivery'], page['page'] + 1, page['pageSha256'])
        delivery.confirm(self.target, self.session, page['delivery'], page['pageSha256'])
        old = delivery.require_confirmed(self.target, self.session, self.revision)
        attempt = delivery.begin_plan(self.target, self.session, old, self.revision)
        delivery.begin(self.target, self.session)
        with self.assertRaisesRegex(ValueError, 'changed while planning'):
            delivery.mark_plan(self.target, self.session, old, self.revision, attempt, 'b' * 64)

    def test_later_plan_invalidates_old_completion_and_confirmation(self):
        page = self.start()
        while page['page'] + 1 < page['pages']:
            page = delivery.page(self.target, self.session, page['delivery'], page['page'] + 1, page['pageSha256'])
        delivery.confirm(self.target, self.session, page['delivery'], page['pageSha256'])
        token = delivery.require_confirmed(self.target, self.session, self.revision)
        first = delivery.begin_plan(self.target, self.session, token, self.revision)
        later = delivery.begin_plan(self.target, self.session, token, self.revision)
        with self.assertRaisesRegex(ValueError, 'plan attempt changed'):
            delivery.mark_plan(self.target, self.session, token, self.revision, first, 'b' * 64)
        delivery.mark_plan(self.target, self.session, token, self.revision, later, 'c' * 64)
        with self.assertRaisesRegex(ValueError, 'plan attempt changed'):
            delivery.mark_plan(self.target, self.session, token, self.revision, first, 'b' * 64)
        with self.assertRaisesRegex(ValueError, 'plan from this chat'):
            delivery.require_confirmed(self.target, self.session, self.revision, require_plan=True, expected_evidence='b' * 64)
        delivery.require_confirmed(self.target, self.session, self.revision, require_plan=True, expected_evidence='c' * 64)

    def test_plan_guard_rejects_late_old_writer_and_allows_ordered_writers(self):
        page = self.start()
        while page['page'] + 1 < page['pages']:
            page = delivery.page(self.target, self.session, page['delivery'], page['page'] + 1, page['pageSha256'])
        delivery.confirm(self.target, self.session, page['delivery'], page['pageSha256'])
        token = delivery.require_confirmed(self.target, self.session, self.revision)
        first = delivery.begin_plan(self.target, self.session, token, self.revision)
        with delivery.plan_guard(self.target, self.session, token, self.revision, first):
            pass
        second = delivery.begin_plan(self.target, self.session, token, self.revision)
        with self.assertRaisesRegex(ValueError, 'plan attempt changed'):
            with delivery.plan_guard(self.target, self.session, token, self.revision, first):
                self.fail('old plan must not publish its selector')
        with delivery.plan_guard(self.target, self.session, token, self.revision, second):
            pass

    def test_confirmed_admission_survives_clock_change_without_retaining_text(self):
        page = self.start()
        while page['page'] + 1 < page['pages']:
            page = delivery.page(self.target, self.session, page['delivery'], page['page'] + 1, page['pageSha256'])
        delivery.confirm(self.target, self.session, page['delivery'], page['pageSha256'])
        token = delivery.require_confirmed(self.target, self.session, self.revision)
        attempt = delivery.begin_plan(self.target, self.session, token, self.revision)
        delivery.mark_plan(self.target, self.session, token, self.revision, attempt, 'c' * 64)
        with patch('time.time', return_value=10**12):
            delivery.require_confirmed(self.target, self.session, self.revision, require_plan=True,
                                       expected_evidence='c' * 64)
        with delivery.database(self.target, self.session) as db:
            pages, expires = db.execute('SELECT pages,expires FROM context_deliveries').fetchone()
        self.assertIsNone(pages)
        self.assertIsNone(expires)

    def test_corrupt_or_incomplete_context_cannot_be_confirmed(self):
        token = delivery.begin(self.target, self.session)
        with self.assertRaisesRegex(ValueError, 'complete mandatory'):
            delivery.store(self.target, self.session, token, self.revision, {'context': {'complete': False}})
        page = self.start()
        with delivery.database(self.target, self.session) as db:
            db.execute('UPDATE context_deliveries SET pages=? WHERE target=?', (json.dumps(['changed']), self.target))
        with self.assertRaisesRegex(ValueError, 'changed'):
            delivery.page(self.target, self.session, page['delivery'], 0, '')

    def test_old_deadline_does_not_discard_unconfirmed_delivery(self):
        with patch('threading.Thread.start', side_effect=AssertionError('background cleanup')):
            page = self.start()
            with delivery.database(self.target, self.session) as db:
                db.execute('UPDATE context_deliveries SET expires=1')
            for clock in [10**12, -123]:
                with patch('time.time', return_value=clock):
                    self.assertEqual(delivery.page(self.target, self.session, page['delivery'], 0, ''), page)
            self.start()
            with self.assertRaisesRegex(ValueError, 'unavailable'):
                delivery.page(self.target, self.session, page['delivery'], 0, '')

    def test_locked_session_store_does_not_lock_another_session(self):
        self.start()
        with delivery.database(self.target, self.session) as locked:
            locked.execute('BEGIN EXCLUSIVE')
            token = delivery.begin(self.target, 'independent-chat')
            page = delivery.store(self.target, 'independent-chat', token, self.revision, self.document)
            self.assertEqual(page['page'], 0)

    def test_scan_and_new_start_do_not_touch_other_unconfirmed_result(self):
        token = delivery.begin(self.target, 'other')
        page = delivery.store(self.target, 'other', token, self.revision,
                              {'operation':'test','exitCode':0}, require_context=False)
        with delivery.database(self.target, 'other') as db:
            db.execute('UPDATE context_deliveries SET expires=1')
        with patch('threading.Thread.start', side_effect=AssertionError('background cleanup')):
            supervisor.service_tick(heartbeat=False)
            self.start()
        args = self.target,'other',token,page['pageSha256']
        result = delivery.confirm(*args,include_document=True)
        with patch('time.time',return_value=10**12):
            self.assertEqual(delivery.confirm(*args,include_document=True),result)
        with delivery.database(self.target, 'other') as db:
            self.assertEqual(db.execute('SELECT pages,expires FROM context_deliveries').fetchone(),(None,None))
