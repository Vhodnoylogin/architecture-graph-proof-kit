"""УСТАРЕЛО: адаптер Read перенесён в infrastructure/deploy/tools/hooks/claude_guard.py."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _compat import forward
forward(__name__, "infrastructure/deploy/tools/hooks/claude_guard.py")
