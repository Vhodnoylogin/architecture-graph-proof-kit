"""Recoverable batch export and verifiable complete local snapshot bundles."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from save_lock import SaveLock
from storage_io import atomic_write

def sha(data):
    return hashlib.sha256(data).hexdigest()

def verify(folder):
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('version') != 1 or manifest.get('complete') is not True or not isinstance(manifest.get('files'), dict):
        raise ValueError('снимок не завершён')
    for name, digest in manifest['files'].items():
        if Path(name).name != name or name in {'.', '..', 'manifest.json'}:
            raise ValueError('неверный путь снимка')
        if sha((folder / name).read_bytes()) != digest:
            raise ValueError('повреждён снимок: ' + name)
    if set(p.name for p in folder.iterdir()) != set(manifest['files']) | {'manifest.json'}:
        raise ValueError('состав снимка расходится с манифестом')
    return manifest

class Batch:
    def __init__(self, out, work=None):
        self.out = Path(out)
        self.work = Path(work) if work is not None else self.out.parent / '.db-export-state'
        self.pending = self.work / 'pending.json'
        self.lock = SaveLock(self.work / 'batch.lock')

    def __enter__(self):
        self.lock.__enter__()
        try:
            self.recover()
        except BaseException:
            self.lock.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args):
        return self.lock.__exit__(*args)

    def recover(self):
        if not self.pending.exists():
            return
        doc = json.loads(self.pending.read_text(encoding='utf-8'))
        generation = doc.get('generation', '')
        if not generation.startswith('batch-') or Path(generation).name != generation:
            raise ValueError('неверный журнал восстановления выгрузки')
        backup = self.work / generation
        restore = []
        for name, old_digest in doc['previous'].items():
            if Path(name).name != name:
                raise ValueError('неверный путь восстановления')
            target = self.out / name
            if old_digest is None:
                restore.append((target, None))
            else:
                data = (backup / 'previous' / name).read_bytes()
                if sha(data) != old_digest:
                    raise ValueError('повреждена резервная копия выгрузки')
                restore.append((target, data.decode('utf-8')))
        for target, content in restore:
            if content is None:
                target.unlink(missing_ok=True)
            else:
                atomic_write(target, content)
        pointer = self.work / 'complete.json'
        if doc.get('previousComplete') is None:
            pointer.unlink(missing_ok=True)
        else:
            atomic_write(pointer, json.dumps(doc['previousComplete'], sort_keys=True))
        self.pending.unlink()
        shutil.rmtree(backup)

    def write(self, plan, optional_skipped=()):
        self.work.mkdir(parents=True, exist_ok=True)
        pointer = self.work / 'complete.json'
        prior = json.loads(pointer.read_text(encoding='utf-8')) if pointer.exists() else None
        if prior and all(path.exists() and path.read_bytes() == content.encode('utf-8') for path, content in plan):
            complete = self.complete()
            manifest = verify(complete)
            if manifest.get('optionalSkipped') == list(optional_skipped) and set(manifest['files']) == {path.name for path, _ in plan} and all((complete / path.name).read_bytes() == content.encode('utf-8') for path, content in plan):
                return []
        folder = Path(tempfile.mkdtemp(prefix='batch-', dir=self.work))
        new, old = folder / 'next', folder / 'previous'
        new.mkdir(); old.mkdir()
        previous = {}
        for path, content in plan:
            if path.parent != self.out:
                raise ValueError('выгрузка вне своего набора')
            atomic_write(new / path.name, content)
            if path.exists():
                data = path.read_bytes()
                atomic_write(old / path.name, data.decode('utf-8'))
                previous[path.name] = sha(data)
            else:
                previous[path.name] = None
        manifest = {'version': 1, 'complete': True, 'optionalSkipped': list(optional_skipped), 'files': {p.name: sha(p.read_bytes()) for p in sorted(new.iterdir())}}
        atomic_write(new / 'manifest.json', json.dumps(manifest, sort_keys=True, indent=2) + '\n')
        verify(new)
        atomic_write(self.pending, json.dumps({'generation': folder.name, 'previous': previous, 'previousComplete': prior}, sort_keys=True))
        changed = []
        try:
            for path, content in plan:
                if not path.exists() or path.read_bytes() != content.encode('utf-8'):
                    atomic_write(path, content)
                    changed.append(path.name)
        except BaseException:
            self.recover()
            raise
        # Portable snapshot = atomic Git commit. Local bundle is independent of
        # union merges and can also be explicitly restored with its manifest.
        atomic_write(self.work / 'complete.json', json.dumps({'generation': folder.name}, sort_keys=True))
        self.pending.unlink()
        retained = {folder.name, prior['generation'] if prior else ''}
        for obsolete in self.work.glob('batch-*'):
            if obsolete.name not in retained and obsolete.is_dir() and not obsolete.is_symlink():
                shutil.rmtree(obsolete)
        return changed

    def complete(self):
        pointer = json.loads((self.work / 'complete.json').read_text(encoding='utf-8'))
        generation = pointer['generation']
        if not generation.startswith('batch-') or Path(generation).name != generation:
            raise ValueError('неверная ссылка снимка')
        folder = self.work / generation / 'next'
        verify(folder)
        return folder
