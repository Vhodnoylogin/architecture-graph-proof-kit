"""Hash-pinned project extensions; discovering configuration never executes code."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/tools'))
from storage_io import atomic_write

KINDS = {'tool-profile', 'data-set', 'knowledge-source'}

def data_sets(data):
    if not isinstance(data, dict):
        raise ValueError('data sets must be an object')
    result = {}
    for name, value in data.items():
        if name.startswith('_'):
            continue
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', name) or not isinstance(value, dict) or not isinstance(value.get('sql'), str) or not value['sql'].strip() or not isinstance(value.get('key'), list) or not value['key'] or not all(isinstance(k, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', k) for k in value['key']) or ('required' in value and type(value['required']) is not bool):
            raise ValueError('invalid data-set definition: ' + name)
        result[name] = value
    return result

def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name):
        raise ValueError('invalid extension ID')
    return name

def load(journal, name):
    journal = Path(journal).resolve()
    folder = journal / 'extensions' / identifier(name)
    if folder.resolve() != folder:
        raise ValueError('extension must not link to another directory')
    path = folder / 'extension.json'
    if path.resolve() != path:
        raise ValueError('extension descriptor must not be a symbolic link')
    descriptor = path.read_bytes()
    doc = json.loads(descriptor.decode('utf-8'))
    if doc.get('version') != 1 or doc.get('id') != name or doc.get('kind') not in KINDS or not isinstance(doc.get('files'), list) or not doc['files']:
        raise ValueError('invalid extension contract')
    hashes = {}
    files = []
    contents = {}
    for rel in doc['files']:
        if not isinstance(rel, str) or Path(rel).is_absolute() or '..' in Path(rel).parts or '\\' in rel:
            raise ValueError('invalid extension path')
        target = folder / rel
        if not target.resolve().is_relative_to(folder) or not target.is_file():
            raise ValueError('own extension file missing')
        raw = target.read_bytes()
        contents[rel] = raw
        hashes[rel] = hashlib.sha256(raw).hexdigest()
        files.append(target)
        if doc['kind'] == 'knowledge-source' and target.suffix.lower() != '.md':
            raise ValueError('knowledge source must be Markdown')
        if doc['kind'] == 'tool-profile':
            data = json.loads(raw.decode('utf-8'))
            if data.get('version') != 1 or not isinstance(data.get('profiles'), dict):
                raise ValueError('invalid extension profiles')
        elif doc['kind'] == 'data-set':
            data_sets(json.loads(raw.decode('utf-8')))
    doc = {**doc, '_contents': contents}
    identity = {'descriptor': hashlib.sha256(descriptor).hexdigest(), 'files': hashes}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return doc, files, digest

def enabled(journal, local, kind):
    config = Path(local) / 'extensions.json'
    state = json.loads(config.read_text(encoding='utf-8')) if config.exists() else {'version': 1, 'enabled': {}}
    if state.get('version') != 1 or not isinstance(state.get('enabled'), dict):
        raise ValueError('invalid extension state')
    result = {}
    for name, expected in sorted(state['enabled'].items()):
        doc, files, digest = load(journal, name)
        if digest != expected:
            raise ValueError('extension changed; verify and explicitly enable again: ' + name)
        if doc['kind'] != kind:
            continue
        for path in files:
            folder = Path(journal).resolve() / 'extensions' / name
            rel = path.relative_to(folder).as_posix()
            if kind == 'knowledge-source':
                result[name + '/' + rel] = {'path': str(path), 'content': doc['_contents'][rel]}; continue
            data = json.loads(doc['_contents'][rel].decode('utf-8'))
            values = data['profiles'] if kind == 'tool-profile' else data_sets(data)
            for key, value in values.items():
                if key in result:
                    raise ValueError('duplicate extension name: ' + key)
                result[key] = value
    return result

def main():
    from paths import P

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('list', 'check', 'enable', 'disable', 'scaffold'))
    parser.add_argument('id', nargs='?')
    parser.add_argument('--kind', choices=sorted(KINDS))
    args = parser.parse_args()
    journal, local = P.repo_project, P.local
    if args.action == 'scaffold':
        name = identifier(args.id)
        if not args.kind: parser.error('scaffold requires --kind')
        folder = journal / 'extensions' / name
        if folder.exists() or folder.resolve() != folder:
            raise ValueError('extension already exists or path is redirected')
        file = 'knowledge.md' if args.kind == 'knowledge-source' else 'config.json'
        doc = {'version': 1, 'id': name, 'kind': args.kind, 'files': [file]}
        text = '# Project knowledge\n\nTags: сущность\n' if args.kind == 'knowledge-source' else json.dumps({'version': 1, 'profiles': {}} if args.kind == 'tool-profile' else {}, indent=2) + '\n'
        atomic_write(folder / file, text)
        atomic_write(folder / 'extension.json', json.dumps(doc, indent=2) + '\n')
        print(str(folder)); return 0
    names = [identifier(args.id)] if args.id else [p.name for p in sorted((journal / 'extensions').glob('*')) if p.is_dir()]
    if args.action in ('enable', 'disable') and not args.id: parser.error('ID required')
    for name in names:
        doc, _, digest = load(journal, name)
        if args.action in ('enable', 'disable'):
            config = local / 'extensions.json'
            state = json.loads(config.read_text(encoding='utf-8')) if config.exists() else {'version': 1, 'enabled': {}}
            if args.action == 'enable': state['enabled'][name] = digest
            else: state['enabled'].pop(name, None)
            atomic_write(config, json.dumps(state, indent=2) + '\n')
        print(name + ': ' + doc['kind'] + ' ' + digest)
    return 0

if __name__ == '__main__':
    try: sys.exit(main())
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr); sys.exit(2)
