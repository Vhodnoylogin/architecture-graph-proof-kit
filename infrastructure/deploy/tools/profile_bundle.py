"""Materialize selected, precompiled procedures for journal review. No runtime imports of projects."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from project_architecture import compile_profile
from workspace_layout import key
from workspace_policy import unique


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode() + b'\n'


def read(path):
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def index(profiles):
    if not isinstance(profiles, list) or not profiles:
        raise ValueError('Select at least one domain')
    result, owners = {}, {}
    for item in profiles:
        if not isinstance(item, dict) or set(item) != {'id','version','purpose','procedures'}:
            raise ValueError('Invalid domain fields')
        name = key(item['id'])
        purpose = item['purpose']
        if (name in result or type(item['version']) is not int or item['version'] < 1
                or not isinstance(purpose, str) or not purpose.strip() or not purpose.isprintable()):
            raise ValueError('Check unique domain, version and purpose')
        rows = item['procedures']
        checked = compile_profile(encode(dict(api=1, project=name, procedures=rows)), name)
        if len(checked['active']) != len(rows):
            raise ValueError('Only complete domain templates may ship')
        for step in rows:
            if step in owners:
                raise ValueError('Multiple owners of '+step)
            owners[step] = name
        result[name] = item
    return result


def lock_for(project, domains):
    items = [domains[k] for k in sorted(domains)]
    body = dict(api=1, project=project, profiles=items)
    return dict(**body, sha256=sha256(encode(body)).hexdigest())


def validate_lock(project, previous):
    if not isinstance(previous, dict) or 'profiles' not in previous:
        raise ValueError('Invalid domain lock')
    old = index(previous['profiles'])
    if encode(previous) != encode(lock_for(project, old)):
        raise ValueError('Wrong project or damaged profile lock')
    return old


def compose(current, profiles, previous=None):
    """Three-way update. Never apply a project decision or replace an active step."""
    project = key(current['project'])
    if current != dict(api=1, project=project, procedures={}) or type(current['api']) is not int:
        compile_profile(encode(current), project)
    document = deepcopy(current)
    rows = document['procedures']
    selected = index(profiles)
    old = {}
    if previous is not None:
        old = validate_lock(project, previous)
    for name, base in old.items():
        incoming = selected.get(name)
        if not incoming or not base['procedures'].keys() <= incoming['procedures'].keys():
            raise ValueError('Detach removed domains or procedures explicitly in the journal: '+name)
        if incoming != base and incoming['version'] <= base['version']:
            raise ValueError('Require a newer domain version: '+name)
    for name, item in sorted(selected.items()):
        for step, row in item['procedures'].items():
            base = old.get(name, {}).get('procedures', {}).get(step)
            if base == row:
                continue
            if base is None:
                if step in rows:
                    raise ValueError('Local procedure already exists: '+step)
            elif rows.get(step) != dict(base, state='proposed'):
                raise ValueError('Reconcile local or active procedure before update: '+step)
            rows[step] = dict(deepcopy(row), state='proposed')
    compile_profile(encode(document), project)
    return dict(document=document, lock=deepcopy(lock_for(project, selected)))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--project', required=True)
    cli.add_argument('--domain', action='append', default=[])
    cli.add_argument('--journal', type=Path, help='Read a committed project and lock from this checkout')
    cli.add_argument('--commit')
    cli.add_argument('--role-profile',action='append',default=[],help='everyday indie enterprise shrapnel creative writer management')
    cli.add_argument('--customize',type=Path,help='Justified additional role capabilities')
    cli.add_argument('--replace-role-digest',help='Explicitly propose replacing a pinned role policy')
    cli.add_argument('--verify', action='store_true', help='Recompute and check staged files against a clean journal scope')
    cli.add_argument('--out', type=Path, help='Fresh staging folder, outside the journal')
    args = cli.parse_args()
    catalog = index(read(Path(__file__).with_name('domains.json')))
    import role_profiles as rp
    from profile_class import configure
    if args.customize and not args.role_profile:
        cli.error('Customize a named role profile')
    changes = read(args.customize) if args.customize else {}
    role = configure(args.project,args.role_profile,changes) if args.role_profile else None
    if role:
        rp.parse(encode(role),project=args.project)
    if args.verify and (not (args.domain or role) or not args.journal):
        cli.error('Verification needs a pinned journal and selected domains')
    if not args.domain and not role:
        print(encode({k: v['purpose'] for k,v in catalog.items()}).decode())
        return
    project = key(args.project)
    if not args.out or bool(args.journal) != bool(args.commit):
        cli.error('Specify --out and pair --journal with --commit')
    previous = raw = lock = saved = None
    current = dict(api=1, project=project, procedures={})
    if args.journal:
        from federated_graph_sources import GitTree
        from layout import project_relative
        if args.out.resolve().is_relative_to(args.journal.resolve()):
            cli.error('Use a staging folder outside the journal')
        tree = GitTree(args.journal, args.commit)
        prefix = project_relative(project) + '/architecture/'
        saved = tree.blob(prefix+'role-plan.json',optional=True)
        raw = tree.blob(prefix+'profile.json', optional=True)
        lock = tree.blob(prefix+'domains.lock.json', optional=True)
        if raw is not None:
            current = json.loads(raw, object_pairs_hook=unique)
            compile_profile(raw, project)
        if lock is not None:
            if raw is None:
                raise ValueError('Missing locked project document')
            previous = json.loads(lock, object_pairs_hook=unique)
            validate_lock(project, previous)
    files = {}
    if role:
        target = 'role-plan.json'
        if saved is not None:
            existing = rp.parse(saved,project)
            if existing['digest'] == role['digest']:
                role = existing
            elif args.replace_role_digest != existing['digest']:
                raise ValueError('Review existing roles and explicitly identify the policy to replace')
            elif existing['state'] == 'adopted':
                target = 'role-plan.next.json'
                if tree.blob(prefix+target, optional=True) is not None:
                    raise ValueError('Resolve existing replacement before proposing another')
        files[target] = encode(role)
        if changes:
            files[target.replace('.json','.reasons.json')] = encode(dict(digest=role['digest'],changes=changes))
    domains = set(args.domain)
    if role and role['policy']['domains']:
        domains.update(role['policy']['domains'])
        if previous:
            domains.update(x['id'] for x in previous['profiles'])
    if domains:
        result = compose(current, [catalog[k] for k in sorted(domains)], previous)
        files.update({'profile.json': encode(result['document']), 'domains.lock.json': encode(result['lock'])})
    receipt = dict(project=project, commit=args.commit,
                   inputs=[sha256(v).hexdigest() if v is not None else None for v in (raw,lock,saved)],
                   outputs={k:sha256(v).hexdigest() for k,v in files.items()})
    files['receipt.json'] = encode(receipt)
    if args.verify:
        for name, data in files.items():
            if (args.out/name).read_bytes() != data:
                raise ValueError('Stale or altered proposal: '+name)
        if (tree.run('status','--porcelain','--ignored','--',prefix+'profile.json',
                     prefix+'domains.lock.json',prefix+'role-plan.json',prefix+'role-plan.next.json').stdout
                or tree.run('rev-parse','HEAD').stdout.decode().strip() != args.commit
                or tree.run('branch','--show-current').stdout.decode().strip() != 'projects/'+project):
            raise ValueError('Reconcile journal scope and regenerate before saving')
    else:
        args.out.mkdir(parents=True, exist_ok=False)
        for name, data in files.items():
            with (args.out/name).open('xb') as stream:
                stream.write(data)
    print(role['digest'] if role else result['lock']['sha256'])


if __name__ == '__main__':
    main()
