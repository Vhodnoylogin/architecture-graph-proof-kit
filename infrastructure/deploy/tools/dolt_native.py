"""Version the project journal's typed rows in a local Dolt repository."""
from __future__ import annotations

from contextlib import contextmanager
from copy import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname
from uuid import uuid4

from dolt_projection import DOLT_DDL, TABLES, normalize, validate_changed_decisions
from storage_io import atomic_write


WORK_BRANCH = 'working'
IDENTITY = '_project_meta_dolt'
IDENTITY_DDL = f'''CREATE TABLE `{IDENTITY}` (
    `project_id` VARCHAR(255) PRIMARY KEY,
    `schema_sha256` CHAR(64) NOT NULL,
    `definitions_sha256` CHAR(64) NOT NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;'''
SCHEMA_SHA = hashlib.sha256((DOLT_DDL + IDENTITY_DDL).encode('utf-8')).hexdigest()
GRAPH_TABLES = ('dependency_nodes', 'dependency_edges')
GRAPH_DDL = """CREATE TABLE dependency_nodes (
    id VARCHAR(96) PRIMARY KEY,
    kind VARCHAR(32) NOT NULL,
    payload LONGTEXT NOT NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
CREATE TABLE dependency_edges (
    relation VARCHAR(32) NOT NULL,
    source_id VARCHAR(96) NOT NULL,
    target_id VARCHAR(96) NOT NULL,
    PRIMARY KEY (relation, source_id, target_id),
    INDEX dependency_edges_source (source_id),
    INDEX dependency_edges_target (target_id)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;"""
GRAPH_SCHEMA_SHA = hashlib.sha256((DOLT_DDL + IDENTITY_DDL + GRAPH_DDL).encode('utf-8')).hexdigest()
# Dolt 2.7.7 SHOW CREATE TABLE canonicalizes column types, keys and collation.
COMMON_DEFINITIONS_SHA = '9050ba2c681b67e1c58d6c0341819feaa499ccf6279e5946c0ec7a8127a035f3'
GRAPH_DEFINITIONS_SHA = '9008d5a3b642d82d532b7362b0291bb706270d1e4f7154de183794699aaa3112'
HASH_RE = re.compile(r'[0-9a-v]{32}')
# Git for Windows rejects long GIT_DIR values before core.longpaths can help.
WINDOWS_GIT_DIR_LIMIT = 220
GIT_CACHE_DIR = Path('.dolt/git-remote-cache') / ('0' * 64) / 'repo.git'


class DoltError(RuntimeError):
    pass


class _RestoreTemporaryDirectory(tempfile.TemporaryDirectory):
    @classmethod
    def _rmtree(cls, name, ignore_errors=False, repeated=False):
        # The rejected restore can contain Git paths longer than Windows' legacy limit.
        if os.name == 'nt' and not name.startswith('\\\\?\\'):
            name = os.path.abspath(name)
            name = ('\\\\?\\UNC\\' + name[2:]) if name.startswith('\\\\') else ('\\\\?\\' + name)
        return super()._rmtree(name, ignore_errors=ignore_errors, repeated=repeated)


class DoltConflict(DoltError):
    pass


def revision_hash(value: str) -> str:
    if not isinstance(value, str) or not HASH_RE.fullmatch(value):
        raise DoltError('expected a full Dolt commit hash')
    return value


def literal(value: int | str | None) -> str:
    if value is None:
        return 'NULL'
    if isinstance(value, str):
        # Encode text without relying on SQL quotation or escaping modes.
        return f"CONVERT(X'{value.encode('utf-8').hex()}' USING utf8mb4)"
    return str(value)


def quote_id(identifier: str) -> str:
    return f'`{identifier}`'


def diagnostic(value: bytes) -> str:
    text = value.decode('utf-8', 'replace').strip()
    text = re.sub(r'((?:https?|ssh)://)[^\s/@]+@', r'\1[redacted]@', text)
    return text[:700]


def git_remote_url(origin: str) -> str:
    """Use the same checked Git location for the Dolt transport and the journal."""
    invalid = 'Use an HTTPS, SSH or absolute local Git origin without embedded credentials'
    if not isinstance(origin, str) or not origin or any(ord(c) < 32 or ord(c) == 127 for c in origin):
        raise DoltError(invalid)
    value = origin.removeprefix('git+')
    if Path(value).is_absolute() and not value.startswith(('\\', '//')):
        return 'git+' + Path(value).resolve().as_uri()
    if '://' not in value and re.fullmatch(r'[\w.-]+@[\w.-]+:[^\s]+', value):
        user_host, path = value.split(':', 1)
        value = f'ssh://{user_host}/{path.removeprefix("/")}'
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise DoltError(invalid) from None
    if '?' in value or '#' in value or parsed.password is not None or value != value.strip():
        raise DoltError(invalid)
    if parsed.scheme == 'file':
        from package_runtime import is_local_origin
        if not is_local_origin(value):
            raise DoltError(invalid)
        return 'git+' + value
    if (parsed.scheme not in ('https', 'ssh') or not value.startswith(parsed.scheme + '://')
            or not parsed.hostname or parsed.netloc.endswith(':') or port == 0
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]*', parsed.hostname)
            or parsed.username is not None and (parsed.scheme != 'ssh'
                                                or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*', parsed.username))
            or not parsed.path.startswith('/') or not parsed.path.strip('/')
            or any(not re.fullmatch(r'[a-zA-Z0-9._~-]+', part) or part in ('.', '..')
                   for part in parsed.path[1:].removesuffix('/').split('/'))):
        raise DoltError(invalid)
    return 'git+' + value


def windows_early_git_config(destination, cwd):
    configured = os.environ.get('GIT_CONFIG_GLOBAL')
    if configured is None:
        home = Path(os.environ.get('HOME') or Path.home())
        xdg = Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config')
        sources = (xdg / 'git' / 'config', home / '.gitconfig')
    elif configured and configured.lower() != os.devnull.lower():
        sources = (cwd / configured,)
    else:
        sources = ()
    entries = ['[include]']
    entries.extend(f'\tpath = {json.dumps(path.as_posix(), ensure_ascii=False)}'
                   for path in sources if path.is_file())
    entries.extend(('[core]', '\tlongpaths = true', ''))
    destination.write_text('\n'.join(entries), encoding='utf-8')


@contextmanager
def git_transport_cwd(cwd: Path, clone_name: str | None):
    cache_dir = cwd / (clone_name or '') / GIT_CACHE_DIR
    if os.name != 'nt' or len(os.fsencode(cache_dir)) <= WINDOWS_GIT_DIR_LIMIT:
        yield cwd, None
        return

    # Dolt derives the Git cache path from its CWD. A short junction keeps the
    # repository on its original volume, including during atomic clone staging.
    with tempfile.TemporaryDirectory(prefix='dlt-') as directory:
        alias = Path(directory) / 'r'
        config = Path(directory) / 'git.config'
        if len(os.fsencode(alias / (clone_name or '') / GIT_CACHE_DIR)) > WINDOWS_GIT_DIR_LIMIT:
            raise DoltError('Windows temporary directory is too deep for Dolt Git transport; use a shorter TEMP path')
        env = dict(os.environ, AI_PROJECT_DOLT_ALIAS=str(alias), AI_PROJECT_DOLT_ALIAS_TARGET=str(cwd))
        command = ("$ErrorActionPreference='Stop'; New-Item -ItemType Junction "
                   '-Path $env:AI_PROJECT_DOLT_ALIAS -Target $env:AI_PROJECT_DOLT_ALIAS_TARGET | Out-Null')
        try:
            result = subprocess.run(
                ['powershell.exe', '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', command],
                capture_output=True, timeout=15, check=False, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode or not alias.is_junction() or alias.resolve() != cwd.resolve():
                detail = diagnostic(result.stderr) or 'the junction target could not be verified'
                raise DoltError(f'cannot create a short Windows path for Dolt Git transport: {detail}')
            # Git init can resolve the alias before reading its new local config.
            # The command environment's core.longpaths arrives too late for that read.
            windows_early_git_config(config, cwd)
            yield alias, config
        except (OSError, subprocess.TimeoutExpired) as error:
            raise DoltError('cannot use a short Windows path for Dolt Git transport') from error
        finally:
            if alias.is_junction():
                alias.rmdir()


class DoltNative:
    def __init__(self, executable: Path, local: Path, project_id: str, *, contract=None, allow_dependency_graph=True):
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', project_id) or len(project_id) > 255:
            raise DoltError('invalid Dolt project id')
        self.executable = Path(executable).resolve()
        self.local = Path(local).resolve()
        self.project_id = project_id
        self.contract = contract
        self.allow_dependency_graph = allow_dependency_graph
        self.home = self.local / 'dolt' / 'home'
        self.repo = self.local / 'dolt' / 'projects' / project_id / 'repository'
        self.transport_ref = f'refs/dolt/projects/{project_id}'
        self._local_origin = None
        self.git_url_aliases = []
        if self.repo.resolve() != self.repo or self.home.resolve() != self.home:
            raise DoltError('Dolt data and configuration must remain in the local project directory')

    def _environment(self):
        config = self.home / '.dolt' / 'config_global.json'
        if not config.exists():
            atomic_write(config, json.dumps({'metrics.disabled': 'true', 'user.name': 'AI Project Meta',
                                             'user.email': 'project-meta@local.invalid'}) + '\n')
        env = dict(os.environ, DOLT_ROOT_PATH=str(self.home), DOLT_DISABLE_EVENT_FLUSH='true',
                   DOLT_DISABLE_VERSION_CHECKS='true', GIT_TERMINAL_PROMPT='0')
        # Git hooks export repository selectors that override even an explicit
        # git -C. Neither the temporary transport nor Dolt's own cache may
        # inherit them. Keep protocol restrictions and injected config intact.
        for key in ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_IMPLICIT_WORK_TREE',
                    'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES',
                    'GIT_QUARANTINE_PATH', 'GIT_SHALLOW_FILE', 'GIT_GRAFT_FILE',
                    'GIT_REPLACE_REF_BASE', 'GIT_PREFIX', 'GIT_NAMESPACE'):
            env.pop(key, None)
        options = [('core.longpaths', 'true')] if os.name == 'nt' else []
        options.extend(self.git_url_aliases)
        count = int(env.get('GIT_CONFIG_COUNT', '0'))
        if os.name == 'nt':
            for index in range(count):
                env.setdefault(f'GIT_CONFIG_VALUE_{index}', '')
        for index, (key, value) in enumerate(options, count):
            env[f'GIT_CONFIG_KEY_{index}'] = key
            env[f'GIT_CONFIG_VALUE_{index}'] = value
        if options:
            env['GIT_CONFIG_COUNT'] = str(count + len(options))
        return env

    def _run(self, *args: str, cwd=None, script=None, timeout=60, check=True, early_git_config=None):
        try:
            options = {'input': script.encode('utf-8')} if script is not None else {'stdin': subprocess.DEVNULL}
            env = self._environment()
            if early_git_config is not None:
                env['GIT_CONFIG_GLOBAL'] = str(early_git_config)
            result = subprocess.run([str(self.executable), *args], cwd=cwd or self.repo,
                                    env=env, capture_output=True, timeout=timeout,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **options)
        except subprocess.TimeoutExpired as error:
            raise DoltError(f'dolt {args[0]} exceeded {timeout} seconds') from error
        except OSError as error:
            raise DoltError(f'cannot run dolt {args[0]}: {error.strerror}') from error
        if check and result.returncode:
            # SQL errors can include the generated statement and author data.
            detail = 'SQL transaction rejected' if script is not None else diagnostic(result.stderr or result.stdout)
            raise DoltError(f'dolt {args[0]} failed (exit {result.returncode}): {detail}')
        return result

    @contextmanager
    def _read_origin(self, operation):
        # A nested Git fetch can exit zero while rejecting a shallow source ref.
        # Only redirect reads, never publications. Dolt stores its own history
        # in the tip tree, independently of the Git transport commit parents.
        url = self._local_origin
        if operation not in ('clone', 'fetch') or not url:
            yield self
            return

        def git(repo, *args):
            try:
                result = subprocess.run(['git', '--no-replace-objects', '-C', str(repo), *args],
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                                        env=self._environment())
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise DoltError('Cannot prepare local Dolt transport') from exc
            if result.returncode:
                raise DoltError('Local Dolt transport: ' + diagnostic(result.stderr))
            return result.stdout.strip()

        source = Path(url2pathname(urlsplit(url).path))
        if git(source, 'rev-parse', '--is-shallow-repository') != b'true':
            yield self
            return
        ref = self.transport_ref
        tree = git(source, 'rev-parse', '--verify', ref + '^{tree}').decode('ascii')
        with _RestoreTemporaryDirectory(dir=self.home) as tmp:
            git(tmp, 'init', '--bare', '--quiet')
            git(tmp, 'fetch', '--no-tags', '--depth=1', '--update-shallow', url, ref + ':' + ref)
            if git(tmp, 'rev-parse', '--verify', ref + '^{tree}') != tree.encode('ascii'):
                raise DoltError('Dolt transport tree changed during restore; retry')
            tip = git(tmp, '-c', 'user.name=AGPK', '-c', 'user.email=restore@local.invalid',
                      'commit-tree', tree, '-m', 'Temporary Dolt transport').decode('ascii')
            git(tmp, 'update-ref', ref, tip)
            git(tmp, 'update-ref', 'HEAD', tip)
            reader = copy(self)
            alias = 'url.' + Path(tmp).as_uri() + '.insteadOf'
            patterns = [url] + [pattern for _, pattern in self.git_url_aliases]
            if os.name == 'nt':
                patterns.append('file://' + urlsplit(url).path.lstrip('/'))
            reader.git_url_aliases = [(alias, pattern) for pattern in patterns]
            yield reader

    def _transport(self, *args, cwd=None, clone_name=None):
        with self._read_origin(args[0]) as client:
            with git_transport_cwd(cwd or self.repo, clone_name) as (directory, config):
                return client._run(*args, cwd=directory, timeout=120, early_git_config=config)

    def _queries(self, statements: list[str], *, cwd=None, revision=None, timeout=60):
        options = () if revision is None else ('--branch', revision_hash(revision))
        result = self._run(*options, 'sql', '-r', 'json', script=';\n'.join(statements) + ';\n',
                           cwd=cwd, timeout=timeout)
        try:
            datasets = [json.loads(line).get('rows', []) for line in result.stdout.decode('utf-8').split('\n')
                        if line.strip()]
        except (ValueError, AttributeError) as error:
            raise DoltError('Dolt SQL did not return structured rows') from error
        if len(datasets) != len(statements):
            raise DoltError('Dolt SQL returned an unexpected number of result sets')
        return datasets

    def _head(self, *, cwd=None):
        rows, = self._queries(["SELECT HASHOF('HEAD') AS revision, ACTIVE_BRANCH() AS branch"], cwd=cwd)
        if len(rows) != 1 or rows[0].get('branch') != WORK_BRANCH:
            raise DoltError(f'Dolt is not on the local {WORK_BRANCH} branch')
        return revision_hash(rows[0].get('revision'))

    def head(self) -> str:
        return self._head()

    def scope_position(self):
        """Identify the branch and exact database contents for a reviewed local save."""
        rows, parents = self._queries([
            "SELECT HASHOF('HEAD') AS revision, ACTIVE_BRANCH() AS branch, DOLT_HASHOF_DB() AS working",
            "SELECT parent_hash FROM dolt_commit_ancestors WHERE commit_hash = HASHOF('HEAD')",
        ])
        if len(rows) != 1 or rows[0].get('branch') != WORK_BRANCH:
            raise DoltError(f'Dolt is not on the local {WORK_BRANCH} branch')
        current = rows[0]
        return (revision_hash(current['revision']), revision_hash(current['working']),
                tuple(revision_hash(row['parent_hash']) for row in parents if row.get('parent_hash') is not None))

    def retained_position(self):
        """Read both draft layers and their committed base in one native statement."""
        rows, = self._queries(["SELECT HASHOF('HEAD') AS base, ACTIVE_BRANCH() AS branch_name, "
                               "DOLT_HASHOF_DB('STAGED') AS staged, DOLT_HASHOF_DB('WORKING') AS working"])
        if len(rows) != 1 or rows[0].get('branch_name') != WORK_BRANCH:
            raise DoltError(f'Dolt is not on the local {WORK_BRANCH} branch')
        return {key: revision_hash(rows[0][key]) for key in ('base', 'staged', 'working')}

    def _working_changes(self):
        changed, merged = self._queries(['SELECT * FROM dolt_status', 'SELECT * FROM dolt_merge_status'])
        if merged and merged[0].get('is_merging'):
            raise DoltConflict('Dolt already has an unresolved merge in the local working branch')
        return changed

    def assert_clean(self) -> None:
        if self._working_changes():
            raise DoltError('Dolt working set has uncommitted changes; inspect it before synchronizing')

    def _author_changes(self):
        changes = self._working_changes()
        writable = set(TABLES)
        if self.contract:
            writable.update(self.contract.table_names)
        if self.allow_dependency_graph:
            writable.update(GRAPH_TABLES)
        for change in changes:
            if change.get('table_name') not in writable or change.get('status') != 'modified' or change.get('staged'):
                raise DoltError('Dolt has changes outside the unstaged author rows; inspect it before saving')
        return [change['table_name'] for change in changes]

    def _definitions(self, *, graph=False, revision=None, cwd=None) -> str:
        clauses = f" AS OF '{revision_hash(revision)}'" if revision is not None else ''
        names = [*TABLES, IDENTITY]
        views = ()
        if self.contract:
            names.extend(self.contract.table_names)
            views = self.contract.view_names
        if graph:
            names.extend(GRAPH_TABLES)
        tables, = self._queries(['SHOW TABLES' + clauses], cwd=cwd)
        if {next(iter(row.values())) for row in tables} != set(names) | set(views):
            raise DoltError('Dolt schema has missing or extra tables')
        schemas = self._queries([f'SHOW CREATE TABLE {quote_id(name)}{clauses}' for name in names], cwd=cwd)
        definitions = []
        allocators = {t.name for t in self.contract.tables if t.auto_increment} if self.contract else set()
        for expected, rows in zip(names, schemas):
            if len(rows) != 1 or rows[0].get('Table') != expected or 'Create Table' not in rows[0]:
                raise DoltError(f'expected a native Dolt table for {expected}')
            definition = rows[0]['Create Table']
            if expected in allocators:
                # SHOW CREATE includes the next allocated value in the table
                # options. The column's AUTO_INCREMENT remains part of the DDL.
                definition = re.sub(r'(?m)^(\) ENGINE=\w+) AUTO_INCREMENT=[0-9]+\b', r'\1', definition)
            definitions.append(definition)
        def digest(items):
            return hashlib.sha256(json.dumps(items, ensure_ascii=False).encode('utf-8')).hexdigest()

        if self.contract and digest(definitions[:len(TABLES) + 1]) != COMMON_DEFINITIONS_SHA:
            raise DoltError('Dolt common journal schema does not match the supported version')
        if graph:
            if digest(definitions[-len(GRAPH_TABLES):]) != GRAPH_DEFINITIONS_SHA:
                raise DoltError('Dolt dependency graph schema does not match the supported version')
            # The existing identity and project Git fingerprint cover the original
            # tables and views. The optional graph definitions are checked separately.
            del definitions[-len(GRAPH_TABLES):]
        if views:
            entries, = self._queries(['SELECT type,name,fragment FROM dolt_schemas' + clauses + ' ORDER BY name'], cwd=cwd)
            if {(row.get('type'), row.get('name')) for row in entries} != {('view', name) for name in views}:
                raise DoltError('Dolt schema has missing or unexpected view definitions')
            definitions.extend(entries)
        return digest(definitions)

    def _schema_hash(self, *, graph=False):
        base = GRAPH_SCHEMA_SHA if graph else SCHEMA_SHA
        if self.contract is None:
            return base
        return hashlib.sha256(f'{base}:{self.contract.checksum}'.encode('ascii')).hexdigest()

    def _validate(self, revision: str | None = None, *, cwd=None) -> bool:
        clause = f" AS OF '{revision_hash(revision)}'" if revision is not None else ''
        rows, = self._queries([f'SELECT project_id,schema_sha256,definitions_sha256 FROM `{IDENTITY}`{clause}'], cwd=cwd)
        if len(rows) != 1 or rows[0].get('project_id') != self.project_id:
            raise DoltError('Dolt project identity does not match the active project')
        schema = rows[0].get('schema_sha256')
        graph = schema == self._schema_hash(graph=True)
        if graph and not self.allow_dependency_graph:
            raise DoltError('Dolt dependency graph requires the direct working store')
        if schema != self._schema_hash(graph=graph):
            raise DoltError('Dolt journal schema does not match the supported version')
        definitions = self._definitions(graph=graph, revision=revision, cwd=cwd)
        if rows[0].get('definitions_sha256') != definitions:
            raise DoltError('Dolt journal schema does not match the supported version')
        if self.contract and self.contract.expected_definitions not in (None, definitions):
            raise DoltError('Dolt schema differs from the Git-pinned definitions')
        return graph

    def subject_check_queries(self):
        return [(name, f'SELECT 1 AS violation FROM ({query}) AS invalid_rows LIMIT 1')
                for name, query in (self.contract.checks if self.contract else ())]

    def validate_subject_checks(self, revision=None, *, cwd=None):
        checks = self.subject_check_queries()
        if not checks:
            return
        rows = self._queries([query for _, query in checks], revision=revision, cwd=cwd, timeout=180)
        failed = [name for (name, _), values in zip(checks, rows) if values]
        if failed:
            raise DoltError('Native dataset invariants failed: ' + ', '.join(failed))

    def _graph_snapshot(self, revision, *, cwd=None):
        from dependency_graph import validate

        clause = f" AS OF '{revision_hash(revision)}'" if revision is not None else ''
        nodes, edges = self._queries([
            f'SELECT id, kind, payload FROM dependency_nodes{clause} ORDER BY id',
            f'SELECT relation, source_id, target_id FROM dependency_edges{clause} ORDER BY relation, source_id, target_id',
        ], cwd=cwd)
        validate(nodes, edges)
        return nodes, edges

    def graph_snapshot(self, revision=None):
        """Read the current graph or the exact graph at a historical checkpoint."""
        if not self._validate(revision):
            return [], []
        return self._graph_snapshot(revision)

    def validate_graph_merge(self, revision, *parents):
        """Check the candidate graph against the preserved schema and both parent histories."""
        from dependency_graph import validate_history

        if self._validate(revision):
            snapshot = self._graph_snapshot(revision)
            for parent in dict.fromkeys(parents):
                if self._validate(parent):
                    validate_history(*self._graph_snapshot(parent), *snapshot)
        elif any(self._validate(parent) for parent in parents):
            raise DoltError('Dolt merge would remove the dependency graph schema')

    def enable_dependency_graph(self):
        """Install the optional schema once. The caller holds the project's SaveLock."""
        if not self.allow_dependency_graph:
            raise DoltError('Dolt dependency graph requires the direct working store')
        before = self.head()
        if self._validate(before):
            return before
        self.assert_clean()
        # DDL commits working changes immediately. Prepare them on an isolated
        # local branch so an interrupted enable leaves the working branch intact.
        branch = 'project-meta-graph-bootstrap-' + uuid4().hex
        self._run('branch', branch, before)
        try:
            self._run('sql', script=(
                f'USE {quote_id(self.repo.name + "/" + branch)};\n'
                f'{GRAPH_DDL}\n'
                f"START TRANSACTION; UPDATE {quote_id(IDENTITY)} SET schema_sha256 = '{self._schema_hash(graph=True)}';\n"
                f"CALL DOLT_ADD('{IDENTITY}', 'dependency_nodes', 'dependency_edges');\n"
                "CALL DOLT_COMMIT('-m', 'Enable dependency graph');"
            ))
            rows, = self._queries([f"SELECT HASHOF('{branch}') AS revision"])
            revision = revision_hash(rows[0].get('revision'))
            if not self._validate(revision):
                raise DoltError('Dolt dependency graph schema was not installed')
            self._graph_snapshot(revision)
            self._run('merge', '--ff-only', revision)
            if self.head() != revision:
                raise DoltError('Dolt dependency graph installation did not reach the verified revision')
            return revision
        finally:
            self._run('branch', '-D', branch, check=False)

    def _install(self, build):
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        if self.repo.exists():
            if not self.repo.is_dir() or any(self.repo.iterdir()):
                raise DoltError('an incomplete Dolt repository exists; inspect it before restoring')
            self.repo.rmdir()
        with _RestoreTemporaryDirectory(prefix='.building-', dir=self.repo.parent) as dirname:
            destination = Path(dirname) / self.repo.name
            revision = build(destination)
            if self._validate(revision, cwd=destination):
                self._graph_snapshot(revision, cwd=destination)
            self.validate_subject_checks(revision, cwd=destination)
            destination.rename(self.repo)
        return revision

    def initialize(self) -> str:
        if (self.repo / '.dolt').is_dir():
            revision = self.head()
            self._validate(revision)
            return revision

        def create(destination):
            destination.mkdir()
            self._run('init', '--initial-branch', WORK_BRANCH, cwd=destination)
            ddl = self.contract.ddl if self.contract else ''
            self._run('sql', script=DOLT_DDL + '\n' + IDENTITY_DDL + '\n' + ddl, cwd=destination)
            definitions = self._definitions(cwd=destination)
            self._run('sql', cwd=destination, script=(
                f"INSERT INTO `{IDENTITY}` VALUES ({literal(self.project_id)}, '{self._schema_hash()}', '{definitions}');\n"
                "CALL DOLT_ADD('-A');\nCALL DOLT_COMMIT('-m', 'Initialize project journal');"
            ))
            return self._head(cwd=destination)

        return self._install(create)

    def snapshot(self, revision: str | None = None):
        revision = revision_hash(revision) if revision is not None else self.head()
        self._validate(revision)
        return self._snapshot(f" AS OF '{revision}'")

    def working_snapshot(self):
        self._validate()
        return self._snapshot('')

    def _snapshot(self, clause):
        datasets = self._queries([f"SELECT {', '.join(map(quote_id, spec.fields))} FROM {quote_id(name)}{clause}"
                                  for name, spec in TABLES.items()])
        # Dolt's JSON formatter omits keys whose SQL value is NULL.
        return normalize({name: [{column: row.get(column) for column in spec.fields} for row in rows]
                          for (name, spec), rows in zip(TABLES.items(), datasets)})

    def stage(self, target: dict, message: str) -> str:
        self.assert_clean()
        before = self.head()
        current = self.snapshot(before)
        wanted = normalize(target)
        validate_changed_decisions(current, wanted)
        statements = []
        tables = []
        for name, spec in TABLES.items():
            old_rows = {tuple(row[column] for column in spec.key): row for row in current[name]}
            new_rows = {tuple(row[column] for column in spec.key): row for row in wanted[name]}
            remove = [key for key, row in old_rows.items() if new_rows.get(key) != row]
            insert = [row for key, row in new_rows.items() if old_rows.get(key) != row]
            if not remove and not insert:
                continue
            tables.append(name)
            table = quote_id(name)
            for key in remove:
                condition = ' AND '.join(f'{quote_id(column)} = {literal(value)}' for column, value in zip(spec.key, key))
                statements.append(f'DELETE FROM {table} WHERE {condition}')
            columns = ', '.join(map(quote_id, spec.fields))
            for row in insert:
                values = ', '.join(literal(row[column]) for column in spec.fields)
                statements.append(f'INSERT INTO {table} ({columns}) VALUES ({values})')
        if not statements:
            return before
        script = ';\n'.join(['START TRANSACTION', *statements,
                            f'CALL DOLT_ADD({", ".join(map(literal, tables))})',
                            f"CALL DOLT_COMMIT('-m', {literal(message)})"]) + ';\n'
        self._run('sql', script=script, timeout=120)
        self.assert_clean()
        return self.head()

    def commit_working(self, message):
        before = self.head()
        tables = self._author_changes()
        if not tables:
            self.graph_snapshot(before)
            return before
        current = self.working_snapshot()
        validate_changed_decisions(self.snapshot(before), current)
        self.validate_subject_checks()
        self.validate_graph_merge(None, before)
        script = ';\n'.join(['START TRANSACTION', f'CALL DOLT_ADD({", ".join(map(literal, tables))})',
                            f"CALL DOLT_COMMIT('-m', {literal(message)})"]) + ';\n'
        self._run('sql', script=script, timeout=120)
        self.assert_clean()
        return self.head()

    def has_author_changes(self):
        """Report unpublished author edits and reject unexpected working changes."""
        return bool(self._author_changes())

    def contains(self, ancestor: str, revision: str | None = None) -> bool:
        ancestor = revision_hash(ancestor)
        revision = revision_hash(revision) if revision is not None else self.head()
        result = self._run('merge-base', ancestor, revision, check=False)
        return result.returncode == 0 and result.stdout.decode('ascii').strip() == ancestor

    def _use_origin(self, git_origin: str) -> str:
        url = git_remote_url(git_origin)
        self.git_url_aliases = []
        parsed = urlsplit(url.removeprefix('git+'))
        self._local_origin = url.removeprefix('git+') if parsed.scheme == 'file' else None
        if parsed.scheme == 'ssh' and '://' not in git_origin:
            # SCP paths relative to the SSH home are not absolute SSH URL paths.
            # Dolt stores the URL form. Restore the exact Git spelling in its child only.
            self.git_url_aliases.append((f'url.{git_origin}.insteadOf', url.removeprefix('git+')))
        elif parsed.scheme == 'file':
            path = parsed.path
            if os.name == 'nt' and re.match(r'^/[A-Za-z]:/', path):
                path = path[1:]
            if '%' in path:
                # Dolt can pass doubly escaped file URL paths to Git.
                # Repair only this origin and only in its child process.
                escaped = f'file://{parsed.netloc}{path.replace("%", "%25")}'
                self.git_url_aliases.append((f'url.{url.removeprefix("git+")}.insteadOf', escaped))
        return url

    def configure_remote(self, git_origin: str) -> None:
        url = self._use_origin(git_origin)
        rows, = self._queries(["SELECT url,params FROM dolt_remotes WHERE name = 'origin'"])
        if not rows:
            self._run('remote', 'add', '--ref', self.transport_ref, 'origin', url)
            return
        actual = rows[0].get('url', '')
        matches = unquote(actual) == unquote(url) if url.startswith('git+file:') else actual == url
        if len(rows) != 1 or not matches or rows[0].get('params', {}).get('git_ref') != self.transport_ref:
            raise DoltError('existing Dolt origin does not match the Git origin and project ref')

    def clone_checkpoint(self, git_origin: str, revision: str) -> str:
        revision = revision_hash(revision)
        url = self._use_origin(git_origin)
        if (self.repo / '.dolt').is_dir():
            self.configure_remote(git_origin)
            self.fetch_checkpoint(revision)
            return self.head()

        def clone(destination):
            self._transport('clone', '--ref', self.transport_ref, '--branch', f'checkpoints/{revision}',
                            url, destination.name, cwd=destination.parent, clone_name=destination.name)
            self._run('checkout', '-b', WORK_BRANCH, revision, cwd=destination)
            if self._head(cwd=destination) != revision:
                raise DoltError('Dolt checkpoint did not restore the expected revision')
            return revision

        return self._install(clone)

    def publish_checkpoint(self, revision: str) -> None:
        revision = revision_hash(revision)
        self.graph_snapshot(revision)
        self.validate_subject_checks(revision)
        branch = f'checkpoints/{revision}'
        rows, = self._queries([f"SELECT hash FROM dolt_branches WHERE name = '{branch}'"])
        if not rows:
            self._run('branch', branch, revision)
        elif rows != [{'hash': revision}]:
            raise DoltError('the local Dolt checkpoint name is already bound to a different revision')
        self._transport('push', 'origin', f'{branch}:{branch}')
        self.fetch_checkpoint(revision)

    def fetch_checkpoint(self, revision: str) -> str:
        revision = revision_hash(revision)
        branch = f'checkpoints/{revision}'
        self._transport('fetch', 'origin', f'refs/heads/{branch}:refs/remotes/origin/{branch}')
        rows, = self._queries([f"SELECT HASHOF('origin/{branch}') AS revision"])
        if rows != [{'revision': revision}]:
            raise DoltError('Dolt checkpoint ref does not match the expected revision')
        self.graph_snapshot(revision)
        self.validate_subject_checks(revision)
        return revision

    def merge_checkpoint(self, revision: str) -> str:
        revision = revision_hash(revision)
        self.assert_clean()
        before = self.head()
        if self.contract or self._validate(revision) or self._validate(before):
            return self.merge_author_checkpoint(revision, before)
        return self._merge_checkpoint(revision, before)

    def _merge_checkpoint(self, revision, before):
        if self.contains(revision, before):
            return before
        result = self._run('merge', '--no-edit', revision, check=False, timeout=120)
        states, = self._queries(['SELECT * FROM dolt_merge_status'])
        if states and states[0].get('is_merging'):
            conflicts, violations = self._queries(['SELECT * FROM dolt_conflicts', 'SELECT * FROM dolt_constraint_violations'])
            affected = sorted({row['table'] for row in conflicts + violations if 'table' in row})
            self._run('merge', '--abort')
            if self.head() != before:
                raise DoltError('Dolt could not restore the original working revision after a conflict')
            suffix = ': ' + ', '.join(affected) if affected else ''
            raise DoltConflict(f'Dolt merge conflict requires resolution{suffix}. Both checkpoint revisions are retained.')
        if result.returncode:
            raise DoltError('Dolt merge failed: ' + diagnostic(result.stderr or result.stdout))
        self.assert_clean()
        return self.head()

    def _matches_author_merge(self, revision):
        states, = self._queries(['SELECT * FROM dolt_merge_status'])
        if not states or not states[0].get('is_merging'):
            return False
        if (states[0].get('target') != f'refs/heads/{WORK_BRANCH}'
                or states[0].get('source_commit') != revision):
            raise DoltConflict('The active Dolt merge is different from the pending project merge')
        return True

    def merge_author_checkpoint(self, revision, before):
        """Validate combined decisions before making an incoming merge durable."""
        revision = revision_hash(revision)
        if self.head() != before:
            raise DoltError('The working branch no longer starts at the pending Dolt revision')
        if self._matches_author_merge(revision):
            # A previous attempt stopped before commit. Start again from its clean parent.
            self._run('merge', '--abort')
        self.assert_clean()
        prior = self.snapshot(before)
        incoming = self.snapshot(revision)
        self.graph_snapshot(revision)
        if self.contains(revision, before):
            return before
        if self.contains(before, revision):
            validate_changed_decisions(prior, incoming)
            self.validate_subject_checks(revision)
            self.validate_graph_merge(revision, before)
            return self._merge_checkpoint(revision, before)

        result = self._run('merge', '--no-commit', '--no-ff', revision, check=False, timeout=120)
        if not self._matches_author_merge(revision):
            raise DoltError('Dolt did not prepare the expected merge: ' + diagnostic(result.stderr or result.stdout))
        try:
            conflicts, violations = self._queries(['SELECT * FROM dolt_conflicts', 'SELECT * FROM dolt_constraint_violations'])
            if conflicts or violations:
                affected = sorted({row['table'] for row in conflicts + violations if 'table' in row})
                raise DoltConflict('Dolt merge conflict requires resolution: ' + ', '.join(affected))
            if result.returncode:
                raise DoltError('Dolt merge failed: ' + diagnostic(result.stderr or result.stdout))
            validate_changed_decisions(prior, self.working_snapshot())
            self.validate_subject_checks()
            self.validate_graph_merge(None, before, revision)
        except (DoltError, ValueError):
            self._run('merge', '--abort')
            if self.head() != before:
                raise DoltError('Dolt could not restore the original working revision after a conflict')
            raise
        self._run('commit', '-m', 'Merge verified project rows', timeout=120)
        self.assert_clean()
        return self.head()
