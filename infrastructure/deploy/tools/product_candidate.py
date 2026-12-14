"""Review a clean product snapshot, build a local ZIP, or verify a named existing artifact."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import zipfile

import candidate_runtime
import context_delivery
import cycle_supervisor as supervisor
import experimental_chat_history as history
from experimental_session_checkpoint import _publish
from experimental_session_isolation import _direct
from save_lock import SaveLock

OPS = {'release-info', 'release-review', 'release-build', 'release-verify'}
HASH = re.compile('[a-f0-9]{64}')
NAME = re.compile('[A-Za-z0-9][A-Za-z0-9._-]{0,119}')
INPUT_LIMIT = 256 * 1024 * 1024


def _bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


def _object(path, limit=65536):
    with _direct(path).open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('The release document exceeds its size limit')
    return json.loads(data)


def _source(repo, project, session, product, checkout):
    intent = repo.parent / 'intent.json'
    if not intent.exists() and not intent.is_symlink():
        return repo
    import experimental_session_router as router
    source = _direct(Path(_object(intent)['source']))
    selected = router.resolve(source, project, session)
    if (not selected or selected['product'] != product or Path(selected['journal']) != repo
            or Path(selected['checkout']) != checkout):
        raise ValueError('Select this product and checkout in the current chat before release review')
    return source


def _relative(name):
    if not isinstance(name, str) or len(name) > 512:
        raise ValueError('Invalid relative release input')
    parts = name.split('/')
    if any(not NAME.fullmatch(p) or p.endswith('.') or p.casefold() == '.git' for p in parts):
        raise ValueError('Use direct relative release input names')
    return PurePosixPath(*parts)


def _recipe(profile):
    value = profile.get('build')
    if not isinstance(value, dict) or set(value) != {'kind', 'check', 'package'} or value['kind'] != 'offline-python-zip':
        raise ValueError('Install the host-reviewed offline Python ZIP recipe for this product')
    for op in ('check', 'package'):
        entry = value[op]
        if (not isinstance(entry, dict) or set(entry) != {'script', 'args'} or _relative(entry['script']).suffix != '.py'
                or not isinstance(entry['args'], list) or len(entry['args']) > 8
                or any(not isinstance(arg, str) or len(arg) > 128 or '\x00' in arg for arg in entry['args'])):
            raise ValueError('Invalid host Python release procedure')
    return value


def _head(checkout):
    revision = supervisor._git(checkout, 'rev-parse', '--verify', 'HEAD').decode().strip()
    if supervisor._git(checkout, 'status', '--porcelain=v1', '--untracked-files=all').strip():
        raise ValueError('Commit the reviewed product files and select the exact clean candidate checkout')
    return revision


def _snapshot(checkout, revision, destination=None):
    if _head(checkout) != revision:
        raise ValueError('The reviewed candidate revision changed')
    entries = supervisor._git(checkout, 'ls-tree', '-r', '-z', revision).split(b'\0')
    if len(entries) > 8193:
        raise ValueError('Too many tracked candidate inputs')
    manifest = []
    size = 0
    for entry in entries:
        if not entry:
            continue
        metadata, raw_name = entry.split(b'\t', 1)
        mode, kind, object_id = metadata.decode('ascii').split()
        name = raw_name.decode('utf8')
        path = _direct(checkout / name)
        if (not path.is_relative_to(checkout) or mode not in {'100644', '100755'} or kind != 'blob'
                or not path.is_file() or any(s.casefold() == '.git' for s in Path(name).parts)):
            raise ValueError('Linked or unavailable release input: ' + name)
        with path.open('rb') as stream:
            raw = stream.read(min(64 * 1024 * 1024, INPUT_LIMIT - size) + 1)
        size += len(raw)
        if size > INPUT_LIMIT or len(raw) > 64 * 1024 * 1024:
            raise ValueError('The materialized release tree exceeds its size limit')
        if raw.startswith(b'version https://git-lfs.github.com/spec/v1\n') and len(raw) < 1024:
            raise ValueError('Materialize the pinned local LFS input: ' + name)
        manifest.append([name, mode, object_id, len(raw), sha256(raw).hexdigest()])
        if destination is not None:
            target = _direct(destination / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(raw)
            if mode == '100755':
                target.chmod(0o755)
    if _head(checkout) != revision:
        raise ValueError('Candidate inputs changed during snapshot')
    return sha256(_bytes(manifest)).hexdigest()


def _check_zip(raw, name):
    if not isinstance(name, str) or not NAME.fullmatch(name) or not name.lower().endswith('.zip'):
        raise ValueError('Invalid local candidate ZIP filename')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = archive.infolist()
        names = {f.filename.casefold() for f in files}
        if (not files or len(files) > 8192 or len(names) != len(files)
                or sum(f.file_size for f in files) > INPUT_LIMIT):
            raise ValueError('Invalid candidate ZIP inventory')
        for file in files:
            path = PurePosixPath(file.filename)
            if (path.is_absolute() or '..' in path.parts or '\\' in file.filename or ':' in file.filename
                    or '\0' in file.orig_filename or (file.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('Unsafe candidate ZIP member')
        if archive.testzip() is not None:
            raise ValueError('Candidate ZIP CRC check failed')
    return len(files)


def _verify_archive(profile, name):
    archives = profile.get('archives', {})
    if not isinstance(name, str) or not NAME.fullmatch(name) or name not in archives:
        raise ValueError('Choose an existing archive named in the host release profile')
    item = archives[name]
    if (not isinstance(item, dict) or set(item) != {'path', 'sha256'} or not isinstance(item['path'], str)
            or not Path(item['path']).is_absolute() or not HASH.fullmatch(str(item['sha256']))):
        raise ValueError('Invalid pinned host archive')
    path = _direct(item['path'])
    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        if not 0 < size <= 1024**3:
            raise ValueError('Invalid pinned archive size')
        digest = sha256()
        total = 0
        while chunk := stream.read(1024 * 1024):
            total += len(chunk)
            if total > size:
                raise ValueError('Archive changed while verifying')
            digest.update(chunk)
    if total != size or digest.hexdigest() != item['sha256']:
        raise ValueError('Archive bytes differ from the pinned SHA-256')
    return {'status': 'verified', 'archive': name, 'path': str(path), 'bytes': size,
            'sha256': digest.hexdigest(), 'verification': 'archive-bytes', 'sourceCommit': None}


def execute(repo, project, session, target, product, checkout, op, details):
    repo, checkout = Path(repo).resolve(), Path(checkout).resolve()
    source = _source(repo, project, session, product, checkout)
    profile_path = _direct(source.parent / 'local/product-release-recipes' / (project + '.json'))
    if not profile_path.is_file():
        raise ValueError('Configure the host release profile at ' + str(profile_path))
    config = _object(profile_path)
    if type(config.get('version')) is not int or config['version'] != 1 or product not in config.get('products', {}):
        raise ValueError('Configure the host release recipe for the enrolled product')
    profile = config['products'][product]
    if op == 'release-verify' and len(details) == 1:
        return _verify_archive(profile, details[0])
    if op == 'release-info' and not details and 'build' not in profile:
        return {'status': 'available', 'archives': sorted(profile.get('archives', {}))}
    recipe = _recipe(profile)
    head = _head(checkout)
    pin = {'project': project, 'product': product, 'checkout': str(checkout), 'sourceCommit': head,
           'recipeSha256': sha256(_bytes(recipe)).hexdigest(), 'inputSha256': _snapshot(checkout, head)}
    if op == 'release-info' and not details:
        return {'status': 'available', **pin, 'recipe': recipe, 'archives': sorted(profile.get('archives', {}))}
    context_delivery.require_confirmed(target['id'], supervisor._session(session), head)
    generation = history.prompt_generation(repo, project, session)
    context = {'version': 1, **pin, 'session': session, 'generation': generation}
    area = _direct(supervisor.host_state() / 'candidate-reviews' / sha256(_bytes([session, project, product])).hexdigest())
    if op == 'release-review' and len(details) == 4:
        revision, inputs, recipe_digest, quote = details
        if (revision, inputs, recipe_digest) != (head, pin['inputSha256'], pin['recipeSha256']):
            raise ValueError('Read release-info and review the current source, inputs and host recipe')
        observed = history.find_direct_quote(Path.home() / '.codex/sessions', session, quote)
        document = {**context, 'message': observed['message'], 'quoteSha256': sha256(quote.encode()).hexdigest()}
        token = sha256(_bytes(document)).hexdigest()
        area.mkdir(parents=True, exist_ok=True)
        _publish(_direct(area / (token+'.json')), _bytes(document))
        return {'status': 'reviewed', 'reviewId': token, 'sourceCommit': head, 'reviewer': 'current-coordinator'}
    if op != 'release-build' or len(details) != 1 or not isinstance(details[0], str) or not HASH.fullmatch(details[0]):
        raise ValueError('Review the exact release candidate before building its local ZIP')
    token = details[0]
    review_file = _direct(area / (token + '.json'))
    if not review_file.is_file():
        raise ValueError('Review the exact release candidate in the current chat before building')
    document = _object(review_file)
    if sha256(_bytes(document)).hexdigest() != token or any(document.get(k) != v for k, v in context.items()):
        raise ValueError('The candidate, release recipe or observed turn changed; review it again')
    delivery = _direct(source.parent / 'local/product-candidates' / project / product / token)
    delivery.mkdir(parents=True, exist_ok=True)
    with SaveLock(delivery / 'candidate.lock', report=False):
        receipt = _direct(delivery / 'receipt.json')
        if receipt.exists():
            prior = _object(receipt)
            if not isinstance(prior, dict) or not NAME.fullmatch(str(prior.get('name', ''))) or prior.get('reviewId') != token:
                raise ValueError('The existing candidate receipt has a different identity')
            saved = _direct(delivery / prior['name'])
            if (saved.stat().st_size > candidate_runtime.MAX_ZIP or sha256(saved.read_bytes()).hexdigest() != prior['sha256']):
                raise ValueError('The existing candidate differs from its receipt')
            return prior
        with tempfile.TemporaryDirectory(prefix='candidate-') as folder:
            snapshot = _direct(folder)
            if _snapshot(checkout, head, snapshot) != pin['inputSha256']:
                raise ValueError('Materialized candidate contents changed after review')
            check, _ = candidate_runtime.run(snapshot, 'check', recipe['check']['script'], recipe['check']['args'])
            archive, raw = candidate_runtime.run(snapshot, 'package', recipe['package']['script'], recipe['package']['args'])
        members = _check_zip(raw, archive['name'])
        if (_head(checkout) != head or history.prompt_generation(repo, project, session) != generation
                or _source(repo, project, session, product, checkout) != source or _object(review_file) != document
                or _recipe(_object(profile_path)['products'][product]) != recipe):
            raise ValueError('The review or source changed before local artifact delivery')
        path = _direct(delivery / archive['name'])
        result = {'status': 'built', 'reviewId': token, **pin, 'name': path.name, 'path': str(path),
                  'sha256': sha256(raw).hexdigest(), 'bytes': len(raw), 'members': members,
                  'offlineCheck': {'script': recipe['check']['script'], 'exitCode': check['exitCode']},
                  'published': False}
        _publish(path, raw)
        _publish(receipt, _bytes(result))
        return result
