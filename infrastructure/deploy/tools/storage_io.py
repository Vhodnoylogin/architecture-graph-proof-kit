"""Атомарная запись выгрузок и состояния сохранения. Теги: хранилище, инструменты"""
import os
import tempfile
from pathlib import Path


def filesystem_path(path: Path) -> Path:
    """Use extended-length Win32 I/O without changing the path stored in receipts."""
    if os.name != "nt":
        return path
    native = os.path.abspath(path)
    if native.startswith(("\\\\?\\", "\\\\.\\")):
        return Path(native)
    if native.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + native[2:])
    return Path("\\\\?\\" + native)


def atomic_write(path: Path, text: str, encoding: str = "utf-8", newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding=encoding, newline=newline,
                                         dir=path.parent, prefix="." + path.name + ".", delete=False) as f:
            name = f.name
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        name = None
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)
