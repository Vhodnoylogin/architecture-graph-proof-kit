"""Codex adapter: maps, skills, AGPK request hooks and optional autosave.
Tags: инструменты, хранилище

python codex_harness.py --root <root> --project-id <id> [--hooks [--push]]
Requires an existing journal. Project migration and client hook trust are separate steps.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import cycle_supervisor
from product_controls import read_policy
from storage_io import atomic_write

BEGIN = '<!-- codex-project-meta:begin -->'
END = '<!-- codex-project-meta:end -->'


def sync_root(root, repo, pid: str, *, hooks=False, push=False, python=None):
    root, repo = Path(root).resolve(), Path(repo).resolve()
    if root != repo.parent:
        raise ValueError('The чат-проект root must be the checkout parent directory')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', pid) or pid in {'admin', 'deploy', 'infrastructure', 'projects', 'local', 'dev', 'store'}:
        raise ValueError('Invalid чат-проект ID')
    project_map = next((repo / "projects" / pid / n for n in ('AI.md', 'CLAUDE.md') if (repo / "projects" / pid / n).is_file()), None)
    if project_map is None or not (repo / 'AI.md').is_file():
        raise ValueError('Prepare the чат-проект journal and map first')
    if push and not hooks:
        raise ValueError('--push requires --hooks')
    cfg_path = root / 'local/paths.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8-sig')) if cfg_path.exists() else {}
    if cfg.get('projectId') and cfg['projectId'] != pid:
        raise ValueError('Another чат-проект is active in this root; a separate migration is required')
    cfg.update(projectId=pid, aiAdapter='codex')
    state_path = root / 'local' / 'codex-adapter.json'
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {'skills': {}}
    targets = []
    new_hashes = dict(state.get('skills', {}))
    sources = {}
    for folder in (repo / 'infrastructure/adapters/codex/skills', repo / "projects" / pid / '.agents/skills'):
        for source in sorted(folder.rglob('*')):
            if source.is_file():
                sources['.agents/skills/' + source.relative_to(folder).as_posix()] = source
    for rel, source in sorted(sources.items()):
        if not source.is_file():
            continue
        if source.is_symlink() or not source.resolve().is_relative_to(repo):
            raise ValueError('Skill source escapes the repository')
        dest = root / rel
        if not dest.resolve().is_relative_to(root):
            raise ValueError('Installed skill path escapes the чат-проект root')
        if dest.resolve() == source:
            continue
        body = source.read_bytes()
        if dest.exists() and dest.read_bytes() != body:
            previous = state.get('skills', {}).get(rel)
            if hashlib.sha256(dest.read_bytes()).hexdigest() != previous:
                raise ValueError('Local skill copy was edited: ' + str(dest))
        targets.append((dest, body))
        new_hashes[rel] = hashlib.sha256(body).hexdigest()
    map_path = root / 'AGENTS.md'
    text = map_path.read_text(encoding='utf-8') if map_path.exists() else ''
    if text.count(BEGIN) != text.count(END) or text.count(BEGIN) > 1:
        raise ValueError('Invalid managed AGENTS.md block')
    block = (BEGIN + '\n# Codex entrypoint for a чат-проект\n'
             'Read the shared map: `' + (repo / 'AI.md').as_posix() + '`.\n'
             'Read the active journal map: `' + project_map.as_posix() + '`.\n'
             'Client-specific knowledge: `' + (repo / 'infrastructure/deploy/knowledge/codex.md').as_posix() + '`.\n'
             'Keep private notes, scripts, downloads and test output only under the active workspace local/scratch/<task>/ (use the configured directory spelling) or its registered task temp directory. Verify the route before writing. Keep versioned files and managed entrypoints in place.\n'
             'Before saving, record the result and next step in your report or goal. Use English for internal records.\n' + END)
    if BEGIN in text:
        start, finish = text.index(BEGIN), text.index(END)
        if finish < start:
            raise ValueError('Invalid AGENTS.md marker order')
        prior = text[start:finish + len(END)]
        if prior != block and state.get('mapHash') != hashlib.sha256(prior.encode()).hexdigest():
            raise ValueError('Managed map block was edited locally')
        text = text[:start] + block + text[finish + len(END):]
    else:
        text = text.rstrip() + ('\n\n' if text.strip() else '') + block + '\n'
    targets.append((map_path, text))
    targets.append((cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + '\n'))
    supervise = ((repo/'architecture-lock.json').is_file() or
                 cycle_supervisor.enabled(repo, pid) or bool(read_policy(repo, pid)))
    if hooks or supervise:
        hook_path = root / '.codex/hooks.json'
        data = json.loads(hook_path.read_text(encoding='utf-8-sig')) if hook_path.exists() else {'hooks': {}}
        if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
            raise ValueError('Invalid Codex hooks.json')
        current = data.setdefault('hooks', {})
        script = repo / 'infrastructure/deploy/tools/hooks/codex_autosave.py'
        command = '"%s" "%s"' % (Path(python or sys.executable).as_posix(), script.as_posix())
        if hooks:
            for event in ('SessionStart', 'UserPromptSubmit', 'Stop'):
                entries = []
                for entry in current.get(event, []):
                    other = [h for h in entry.get('hooks', []) if 'codex_autosave.py' not in h.get('command', '')]
                    if other:
                        entries.append({**entry, 'hooks': other})
                entries.append({'hooks': [{'type': 'command', 'command': command + (' --push' if push else ''), 'timeout': 180}]})
                current[event] = entries
        if supervise:
            cycle_supervisor.add_client_hooks(current, repo, pid, 'codex', python or sys.executable)
        targets.append((hook_path, json.dumps(data, ensure_ascii=False, indent=2) + '\n'))
    # Preflight above detects conflicts before modifying any target.
    if any(not dest.resolve().is_relative_to(root) for dest, _ in targets + [(state_path, '')]):
        raise ValueError('Adapter target escapes the чат-проект root')
    if supervise:
        cycle_supervisor.enable(repo, pid)
    for dest, body in targets:
        if not dest.exists() or dest.read_bytes() != (body.encode('utf-8') if isinstance(body, str) else body):
            atomic_write(dest, body.decode('utf-8') if isinstance(body, bytes) else body)
    atomic_write(state_path, json.dumps({'skills': new_hashes, 'mapHash': hashlib.sha256(block.encode()).hexdigest()}, indent=2) + '\n')
    messages = ['Codex map and skills: ' + str(root)]
    if supervise:
        messages.append('AGPK command hooks prepared. Confirm client trust and verify an explicit AGPK request in a new chat.')
    if hooks:
        messages.append('Autosave hooks prepared. Verify client trust.')
    return messages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--project-id', required=True)
    parser.add_argument('--hooks', action='store_true')
    parser.add_argument('--push', action='store_true')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[3]
    try:
        for line in sync_root(args.root, repo, args.project_id, hooks=args.hooks, push=args.push):
            print(line)
        return 0
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
