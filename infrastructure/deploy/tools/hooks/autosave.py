"""УСТАРЕЛО: совместимый вызов infrastructure/deploy/tools/hooks/claude_autosave.py; адаптер Claude Code."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "infrastructure/admin/tools"))
from _compat import forward
forward(__name__, "infrastructure/deploy/tools/hooks/claude_autosave.py")
