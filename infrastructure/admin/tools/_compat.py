"""Совместимость старых команд с инструментами развёртки."""
import importlib.util
import runpy
import sys
from pathlib import Path

def forward(name, relative):
    repo = Path(__file__).resolve().parents[3]
    for folder in (repo / "infrastructure/admin/tools", repo / "infrastructure/deploy/tools"):
        sys.path.insert(0, str(folder))
    target = repo / relative
    if name == "__main__":
        runpy.run_path(str(target), run_name=name)
    else:
        spec = importlib.util.spec_from_file_location(name, target)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
