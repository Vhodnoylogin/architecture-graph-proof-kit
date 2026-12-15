"""User-history snapshots are evidence of bytes, never semantic authorization."""
import base64
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import experimental_chat_history as history

SESSION = '00000000-0000-0000-0000-000000000111'


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.file = self.root / '2026/12/10' / f'rollout-test-{SESSION}.jsonl'
        self.file.parent.mkdir(parents=True)
        self.rows = [{'type': 'session_meta', 'payload': {'id': SESSION, 'session_id': SESSION}}]
        self.message('Do the task')
        self.flush()

    def message(self, text):
        self.rows.append({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
            'id': f'msg_00000000-0000-0000-0000-{len(self.rows):012x}',
            'content': [{'type': 'input_text', 'text': text}, {'type': 'input_image', 'image_url': 'private'}],
            'internal_chat_message_metadata_passthrough': {'content_item_kinds': ['user.text', 'user.image'],
                'content_item_metadata': [{'provenance': {'type': 'user'}}, {}]}}})

    def flush(self):
        self.file.write_text(''.join(json.dumps(row) + '\n' for row in self.rows), encoding='utf8')

    def test_intake_without_private_checkout_or_owner_pin(self):
        import experimental_primary_operations as ops
        root = self.root/'machine'
        repo = root/'journal'
        repo.mkdir(parents=True)
        sessions = (root/'.codex/sessions')
        sessions.mkdir(parents=True)
        import shutil
        shutil.copytree(self.file.parent,sessions/'2026/12/10')
        args = [repo,'demo',SESSION,'app',root/'product','decision']
        details = ['step','Review task','Do the task']
        with patch.object(Path,'home',return_value=root), patch.object(ops,'verify_projection'), \
             patch('workspace_layout.git',return_value='a'*40), patch.object(ops.decision_task,'record') as formal:
            result = ops.execute(*args,details)
            self.assertEqual(result,ops.execute(*args,details))
            self.assertFalse(result['admission'])
            self.assertNotIn('ownerCommit',result)
            self.assertEqual(result['status'],'assignment-recorded')
            self.assertEqual(len(list((root/'local/assignment-intake/demo').glob('*.request.json'))),1)
            with self.assertRaisesRegex(ValueError,'absent or ambiguous'):
                ops.execute(*args,details[:2]+['Invented quote'])
            formal.assert_not_called()

    def test_later_user_input_invalidates_live_snapshot_but_historical_prefix_replays(self):
        first = history.snapshot(self.root, SESSION)
        self.rows[1]['payload']['content'][1]['image_url'] = 'other attachment'
        self.flush()
        self.assertNotEqual(first, history.snapshot(self.root, SESSION))
        self.rows[1]['payload']['content'][1]['image_url'] = 'private'
        self.flush()
        self.message('Actually cancel that task')
        self.flush()
        self.assertNotEqual(first, history.snapshot(self.root, SESSION))
        self.assertEqual(first, history.snapshot(self.root, SESSION, prefix_count=1))
        self.rows[1]['payload']['content'][0]['text'] = 'Other user text'
        self.flush()
        self.assertNotEqual(first, history.snapshot(self.root, SESSION, prefix_count=1))

    def test_ambiguous_provenance_and_partial_record_fail_closed(self):
        self.rows[1]['payload']['internal_chat_message_metadata_passthrough']['content_item_metadata'][0] = {}
        self.flush()
        with self.assertRaisesRegex(ValueError, 'provenance'):
            history.snapshot(self.root, SESSION)
        self.rows[1]['payload']['internal_chat_message_metadata_passthrough']['content_item_metadata'][0] = {'provenance': {'type':'user'}}
        self.flush()
        with self.file.open('ab') as output:
            output.write(b'{"type":')
        with self.assertRaisesRegex(ValueError, 'unfinished'):
            history.snapshot(self.root, SESSION)

    def test_prompt_generation_changes_only_for_this_session(self):
        supervisor = history.supervisor
        with patch.object(supervisor, 'host_state', return_value=self.root / 'host'):
            with self.assertRaisesRegex(ValueError, 'generation is unavailable'):
                history.prompt_generation(self.root, 'demo', SESSION)
            def emit(session, turn):
                with supervisor.database() as db:
                    db.execute('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)',
                        (supervisor._path(self.root), 'demo', 'codex', supervisor._session(session),
                         supervisor._session(turn), 'UserPromptSubmit', 1.0))
            emit(SESSION, 'turn-one')
            before = history.prompt_generation(self.root, 'demo', SESSION)
            emit('00000000-0000-0000-0000-000000000112', 'other-turn')
            self.assertEqual(before, history.prompt_generation(self.root, 'demo', SESSION))
            emit(SESSION, 'turn-two')
            self.assertNotEqual(before, history.prompt_generation(self.root, 'demo', SESSION))

    def test_quote_resolves_only_unambiguous_direct_user_text(self):
        found = history.find_direct_quote(self.root, SESSION, 'Do the task')
        self.assertEqual(found['thread'], SESSION)
        self.assertEqual(found['message'], self.rows[1]['payload']['id'])
        self.message('Do the task again')
        self.flush()
        with self.assertRaisesRegex(ValueError, 'absent or ambiguous'):
            history.find_direct_quote(self.root, SESSION, 'Do the task')
        self.assertEqual(history.find_direct_quote(self.root, SESSION, 'again')['message'],
                         self.rows[-1]['payload']['id'])
        payload = self.rows[-1]['payload']
        payload['content'][1] = {'type': 'input_text', 'text': 'ATTACHMENT-ONLY'}
        payload['internal_chat_message_metadata_passthrough']['content_item_kinds'][1] = 'attachment.text'
        self.flush()
        with self.assertRaisesRegex(ValueError, 'absent or ambiguous'):
            history.find_direct_quote(self.root, SESSION, 'ATTACHMENT-ONLY')

    def test_old_turn_without_item_provenance_is_bound_only_as_context(self):
        meta = self.rows[1]['payload']['internal_chat_message_metadata_passthrough']
        del meta['content_item_metadata']
        self.message('Current authenticated request')
        self.flush()
        first = history.snapshot(self.root, SESSION)
        self.assertEqual(first['userMessages'], 2)
        self.assertEqual(history.find_direct_quote(self.root, SESSION, 'Current authenticated request')['message'],
                         self.rows[-1]['payload']['id'])
        with self.assertRaisesRegex(ValueError, 'absent or ambiguous'):
            history.find_direct_quote(self.root, SESSION, 'Do the task')
        self.rows[1]['payload']['content'][0]['text'] = 'Changed old turn'
        self.flush()
        self.assertNotEqual(first, history.snapshot(self.root, SESSION))

    def test_archived_segment_and_resumed_segment_both_supply_history(self):
        # zstd frame containing this thread's metadata and one direct user message.
        frame = base64.b64decode(
            'KLUv/WDWAEUHAHKMJR5gR9wGCGrV9nJTTHuxBYs+aEDoPkBDdN1ZGkwxMQyE1lrR2tHQUzRYy94UAHxoFqgEYdYmzXxMXd+h+hJ'
            'DKaeLrfmDinZd2QazzZpnMZW9gZ/UB9iqGaZJcNJbsXUZi8woaxE5ZlwEAhTCy8856At2KmRdjHF/CK2hEwRhKBiefuSb9OOW'
            'cjh29GtclK5kRn46skO/CSEgQEJkKn2DADgJSLxcWHBCADVg095L4wqxAaPOXLAnsPxtmRJA8LLGtqaFFA1+wojLsIJpEggEG'
            'KKrhXEp3OEAwt+hTaAUAWPaVMuSOT0=')
        resumed = self.file.with_name(self.file.stem + '_00000000-0000-0000-0000-000000000112.jsonl')
        self.file.rename(resumed)
        archive = self.file.with_suffix('.jsonl.zst')
        archive.write_bytes(frame)
        self.assertEqual(history.snapshot(self.root, SESSION)['userMessages'], 2)
        self.assertEqual(history.find_direct_quote(self.root, SESSION, 'Earlier instruction')['message'],
                         'msg_00000000-0000-0000-0000-000000000136')
        self.assertEqual(history.find_direct_quote(self.root, SESSION, 'Do the task')['message'],
                         self.rows[1]['payload']['id'])
        earlier = history.snapshot(self.root, SESSION, prefix_count=1)
        self.rows[1]['payload']['content'][0]['text'] = 'Changed newer turn'
        resumed.write_text(''.join(json.dumps(row) + '\n' for row in self.rows), encoding='utf8')
        self.assertEqual(earlier, history.snapshot(self.root, SESSION, prefix_count=1))
        archive.write_bytes(frame[:-1])
        with self.assertRaisesRegex(ValueError, 'unfinished frame'):
            history.find_direct_quote(self.root, SESSION, 'Changed newer turn')

    def test_large_tool_output_and_same_length_change_are_checked_on_replay(self):
        expected = history.snapshot(self.root, SESSION)
        self.rows.insert(1, {'type': 'response_item', 'payload': {'type': 'custom_tool_call_output',
                          'output': 'x' * (9 * 1024 * 1024)}})
        self.flush()
        self.assertEqual(expected, history.snapshot(self.root, SESSION))
        self.assertEqual(expected, history.snapshot(self.root, SESSION))
        self.rows[-1]['payload']['content'][0]['text'] = 'No the task'
        self.flush()
        self.assertNotEqual(expected, history.snapshot(self.root, SESSION))

    def test_single_segment_keeps_the_existing_receipt_digest(self):
        from hashlib import sha256
        payload = self.rows[1]['payload']
        metadata = payload['internal_chat_message_metadata_passthrough']
        def canonical(value):
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        context = canonical({'metadata': metadata, 'content': payload['content']})
        expected = [{'id': payload['id'], 'texts': ['Do the task'], 'contextSha256': sha256(context).hexdigest()}]
        self.assertEqual(history.snapshot(self.root, SESSION)['userMessagesSha256'], sha256(canonical(expected)).hexdigest())

    def test_each_segment_must_match_thread_and_duplicate_segments_are_ambiguous(self):
        resumed = self.file.with_name(self.file.stem + '_00000000-0000-0000-0000-000000000112.jsonl')
        rows = [{'type': 'session_meta', 'payload': {'id': SESSION, 'session_id': 'foreign'}}]
        resumed.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'identity differs'):
            history.find_direct_quote(self.root, SESSION, 'Do the task')
        self.file.with_suffix('.jsonl.zst').write_bytes(b'invalid data')
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            history.snapshot(self.root, SESSION)


if __name__ == '__main__':
    unittest.main()
