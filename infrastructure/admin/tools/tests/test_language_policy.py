"""Scoped language checks for mandatory common entrypoints, preserving owner terminology."""
from pathlib import Path
import re
import unittest

REPO = Path(__file__).resolve().parents[4]


class EntryLanguageTests(unittest.TestCase):
    def test_mandatory_entry_prose_uses_english(self):
        # This is a regression guard for managed entrypoints, not a ban on original evidence.
        for name in ('AI.md','AGENTS.md','infrastructure/adapters/codex/AGENTS.md',
                     'infrastructure/admin/knowledge/architecture.md'):
            text=(REPO/name).read_text(encoding='utf-8')
            text=re.sub('чат-проект', '', text, flags=re.I)
            self.assertIsNone(re.search('[а-яё]',text,re.I),name)


if __name__ == '__main__': unittest.main()
