"""УСТАРЕЛО: совместимый вызов infrastructure/deploy/tools/hooks/claude_autosave.py; реализация хранится в deploy."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _compat import forward
forward(__name__, 'infrastructure/deploy/tools/hooks/claude_autosave.py')
