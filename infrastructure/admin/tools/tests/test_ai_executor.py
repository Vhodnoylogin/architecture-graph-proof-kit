from pathlib import Path
import sys
import json
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
from ai_executor import answer, validate, CODEX


class TestAIAnswer(unittest.TestCase):
    def setUp(self):
        self.events = [
            {"type":"thread.started","thread_id":"thread-1"},
            {"type":"turn.started"},
            {"type":"item.completed","item":{"type":"agent_message",
                "phase":"final_answer","text":"Граница — ноль"}},
            {"type":"turn.completed"}]

    def parse(self):
        return answer("codex-jsonl", "\n".join(map(json.dumps,self.events)).encode())

    def reject(self):
        with self.assertRaises(ValueError):
            self.parse()

    def test_completed(self):
        self.assertEqual(self.parse(),"Граница — ноль")

    def test_missing_thread(self):
        del self.events[0]
        self.reject()

    def test_blank_thread(self):
        self.events[0]["thread_id"]=" "
        self.reject()

    def test_unfinished(self):
        self.events.pop()
        self.reject()

    def test_duplicate_answer(self):
        self.events.insert(2,self.events[2])
        self.reject()

    def test_second_turn(self):
        self.events.extend(self.events[1:])
        self.reject()

    def test_commentary(self):
        self.events[2]["item"]["phase"]="commentary"
        self.reject()

    def test_blank_answer(self):
        self.events[2]["item"]["text"]=" "
        self.reject()

    def test_tool_use(self):
        self.events.insert(2,{"type":"item.completed","item":{"type":"command_execution"}})
        self.reject()

    def test_error(self):
        self.events.insert(2,{"type":"error"})
        self.reject()

    def test_bad_event(self):
        self.events.insert(2,None)
        self.reject()

    def test_text(self):
        self.assertEqual(answer("text-utf8","ноль".encode()),"ноль")

    def test_empty(self):
        with self.assertRaises(ValueError):
            answer("text-utf8",b" ")

    def test_unknown(self):
        with self.assertRaises(ValueError):
            answer("other",b"answer")

    def test_denied_provider(self):
        with self.assertRaises(ValueError):
            validate(dict(position='provider-agent',protocol='codex-jsonl',args=CODEX))

    def test_unsafe_invocation(self):
        with self.assertRaises(ValueError):
            validate(dict(position='provider-agent',protocol='codex-jsonl',args=[],allowProvider=True))

from unittest.mock import Mock,patch
from contextlib import nullcontext
from tempfile import TemporaryDirectory
from workspace_layout import write
from role_runtime import after_plan, registration


class PlanLaunch(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()/'role-executors.json'
        self.task = Mock()
        self.task.layout.paths = dict(state=self.path.parent,journal=self.path.parent)
        self.task.locked.side_effect = nullcontext
        self.task.load.return_value = dict(instance='lab',plan='check')
        write(self.path,dict(autoPlan=['critic'],digest='pin'))
        def replace(name,**kw):
            p=patch(name,**kw)
            self.addCleanup(p.stop)
            return p.start()
        replace('role_runtime.git',return_value='sha')
        self.resolve=replace('project_architecture.resolve',return_value=dict(
            rolePlan=dict(state='adopted',digest='pin')))
        self.launch=replace('role_runtime._dispatch',side_effect=[
            dict(missing={}),dict(status='complete')])

    def test_no_opt_in(self):
        write(self.path,{})
        after_plan(self.task,'check')
        self.launch.assert_not_called()

    def test_no_duplicate(self):
        after_plan(self.task,'check')
        after_plan(self.task,'check',retry=True)
        self.assertEqual(self.launch.call_count,2)

    def test_failure_requires_explicit_retry(self):
        self.launch.side_effect=[dict(missing={}),dict(status='failed')]
        after_plan(self.task,'check')
        self.assertEqual(after_plan(self.task,'check')['previousStatus'],'failed')

    def test_retry(self):
        self.launch.side_effect=[dict(missing={}),dict(status='failed'),
                                 dict(missing={}),dict(status='complete')]
        after_plan(self.task,'check')
        self.assertEqual(after_plan(self.task,'check',retry=True)['status'],'complete')

    def test_drift(self):
        after_plan(self.task,'check')
        self.resolve.return_value={}
        with self.assertRaises(ValueError):
            after_plan(self.task,'check')

    def test_ambiguous_consent(self):
        self.path.write_bytes(b'{"allowProvider":false,"allowProvider":true}')
        with self.assertRaises(ValueError):
            registration(self.path)

    def test_start_with_changed_plan_after_wait(self):
        from workspace import task_command
        task=Mock()
        task.layout.paths=dict(journal=self.path.parent)
        task.path.exists.return_value=True
        task.load.return_value=dict(phase='starting')
        task.start.return_value=dict(phase='active',plan='old')
        task.resume.return_value=dict(phase='active',plan='new',products=[])
        with patch('workflow_entry.policies',return_value={}):
            task_command(task,'start',dict(products=[],objective='demo',plan='new'),Mock(project=None))
        task.resume.assert_called_once_with(plan='new')
