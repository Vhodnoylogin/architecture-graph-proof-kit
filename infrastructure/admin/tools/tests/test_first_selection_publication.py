"""A first retained selection becomes visible together with its complete record."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_resume_after_fault as recovery

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import experimental_session_router as router
import session_drafts as drafts


CRASH_WRITER = """import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import experimental_session_router as router

lock, retained = map(Path, sys.argv[2:4])
route = json.loads(sys.argv[4])

def before_file(temp, path):
    assert Path(path).name == retained.name
    assert router._read_record(Path(temp)) == route
    os._exit(23)

def before_directory(temp, path):
    assert Path(path) == retained.parent
    assert router._read_record(Path(temp) / retained.name) == route
    os._exit(24)

with router.SaveLock(lock, report=False):
    if sys.argv[5] == 'file':
        os.replace = before_file
    else:
        router.durable_replace = before_directory
    router._retain_selection(retained, route)
"""


class FirstSelectionPublication(unittest.TestCase):
    git = staticmethod(recovery.ResumeDraftTests.git)
    _event = recovery.ResumeDraftTests._event
    command = recovery.ResumeDraftTests.command

    def setUp(self):
        recovery.ResumeDraftTests.setUp(self)
        self.route['productCommit'] = self.git(self.product, 'rev-parse', 'HEAD').decode().strip()
        source, token, self.marker = router._route_path(*self.args[:3])
        self.lock = self.marker.with_suffix('.lock')
        self.identity = (self.route['product'], self.route['sourceCheckout'])
        key = router.workspace_token(source, self.project, self.session, *self.identity)
        self.retained = self.marker.parent / token / (key + '.json')

    def publish(self):
        with router.SaveLock(self.lock, report=False):
            router._retain_selection(self.retained, self.route)

    def test_crash_before_each_rename_keeps_empty_session_resumable_then_retry_can_rebind(self):
        for point, code in [('file', 23), ('directory', 24)]:
            with self.subTest(point=point):
                child = subprocess.run([sys.executable, '-B', '-c', CRASH_WRITER, str(TOOLS),
                                        str(self.lock), str(self.retained), json.dumps(self.route), point],
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=15)
                self.assertEqual(child.returncode, code)
                self.assertTrue(self.lock.is_file())
                self.assertFalse(self.marker.exists())
                self.assertFalse(self.retained.parent.exists())
                self.assertEqual(json.loads(self.command('session-save-stop'))['snapshot'], 'no-private-route')
                self.assertFalse(self.lock.exists())
                self._event('UserPromptSubmit', prompt='Resume work')
                self.assertFalse(drafts.is_paused(*self.args[:3]))

        self.publish()
        self.assertEqual(router._read_record(self.retained), self.route)
        self.assertFalse(self.marker.exists())
        self.assertEqual(json.loads(self.command('session-save-stop'))['snapshot'], 'route-unavailable')
        result = json.loads(self.command('session-rebind', *self.identity))
        self.assertFalse(result['admission'])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(router._read_record(self.marker), self.route)

    def test_lost_or_foreign_record_cannot_be_treated_as_a_first_attempt(self):
        self.publish()
        self.retained.unlink()
        self.assertTrue(self.retained.parent.is_dir())
        for condition in ('lost', 'foreign'):
            with self.subTest(condition=condition):
                if condition == 'foreign':
                    self.retained.write_text(json.dumps({**self.route, 'session': 'other'}), encoding='utf8')
                    with self.assertRaisesRegex(ValueError, 'identity changed'):
                        self.publish()
                    self.assertEqual(router._read_record(self.retained)['session'], 'other')
                self.assertEqual(json.loads(self.command('session-save-stop'))['snapshot'], 'route-unavailable')
                self.assertIn('unavailable', self.command('session-rebind', *self.identity))
                self._event('UserPromptSubmit', prompt='Resume work')
                self.assertTrue(drafts.is_paused(*self.args[:3]))
                self.assertFalse(self.marker.exists())

    def test_failed_publication_removes_only_its_own_staging_directory(self):
        self.marker.parent.mkdir(parents=True)
        neighbor = self.marker.parent / '.selection-other'
        neighbor.mkdir()
        with patch.object(router, 'durable_replace', side_effect=OSError('publication failed')):
            with self.assertRaisesRegex(OSError, 'publication failed'):
                self.publish()
        self.assertEqual(list(self.marker.parent.glob('.selection-*')), [neighbor])
        self.assertFalse(self.retained.parent.exists())
        self.publish()
        self.assertEqual(router._read_record(self.retained), self.route)
