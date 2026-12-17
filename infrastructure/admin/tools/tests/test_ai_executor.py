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
