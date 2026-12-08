"""Coordinate AGPK native launches across project sessions using one local queue."""
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

from host_resources import attach_windows_job, process_identity, snapshot, stop_group
from local_execution import require_local_execution


class ResourceUnavailable(OSError):
    """The declared request cannot be satisfied on this host."""


@dataclass(frozen=True)
class Resources:
    ram_mib: int = 128
    cpu_slots: int = 1
    vram_mib: int = 0
    gpu: str | int | None = None

    def __post_init__(self):
        for name in ('ram_mib', 'cpu_slots', 'vram_mib'):
            value = getattr(self, name)
            if type(value) is not int or not int(name == 'cpu_slots') <= value <= 2**31 - 1:
                raise ValueError(f'Invalid resource value: {name}')
        if type(self.gpu) is int and self.gpu >= 0:
            object.__setattr__(self, 'gpu', str(self.gpu))
        if self.gpu is not None and (not self.vram_mib or not _label(self.gpu)):
            raise ValueError('A GPU identifier requires a positive VRAM request')


def _label(value):
    return isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}', value)


def host_state():
    override = os.environ.get('AGPK_HOST_STATE')
    if override:
        location = Path(override).expanduser()
        if not location.is_absolute():
            raise ValueError('AGPK_HOST_STATE must be an absolute path')
        return location.resolve()
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'AGPK' / 'host'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'AGPK' / 'host'
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state') / 'agpk' / 'host'


@contextmanager
def singleton(name, root=None):
    """A process-lifetime lock for host services using the same state directory."""
    if not _label(name) or ':' in name:
        raise ValueError('Invalid singleton name')
    root = host_state() if root is None else Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / f'{name}.lock').open('a+b') as lock:
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt

            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno not in (13, 36):
                    raise
                raise BlockingIOError(f'Host service {name} already holds its lock') from exc
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


SCHEMA = '''
CREATE TABLE IF NOT EXISTS queue (
    position INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, project_id TEXT, tool TEXT NOT NULL,
    state TEXT NOT NULL, reason TEXT, queued_at REAL NOT NULL,
    admitted_at REAL, finished_at REAL, return_code INTEGER,
    ram_mib INTEGER NOT NULL, cpu_slots INTEGER NOT NULL, vram_mib INTEGER NOT NULL, gpu TEXT,
    owner_pid INTEGER NOT NULL, owner_identity TEXT NOT NULL, child_pid INTEGER, child_identity TEXT
);
CREATE INDEX IF NOT EXISTS queue_state ON queue(state, position);
'''


def _alive(pid, start):
    if pid is None or start is None:
        return False
    actual = process_identity(pid)
    return actual is not None and (start == actual or '?' in (start, actual))


def _fits(job, cpu, ram, gpu):
    return (job['cpu_slots'] <= cpu and job['ram_mib'] <= ram
            and job['vram_mib'] <= gpu.get(job['gpu'], 0))


class Queue:
    def __init__(self, root=None):
        self.root = host_state() if root is None else Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / 'resource-queue-v1.sqlite3'
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def submit(self, tool, resources, project_id):
        if not _label(tool) or (project_id is not None and not _label(project_id)):
            raise ValueError('Invalid tool or project identifier')
        pid = os.getpid()
        identity = process_identity(pid)
        if identity is None:
            raise OSError('Cannot identify the requesting local process')
        ticket = uuid4().hex
        with closing(self.connect()) as db, db:
            db.execute('''INSERT INTO queue
                (id, project_id, tool, queued_at, state, ram_mib, cpu_slots, vram_mib, gpu,
                 owner_pid, owner_identity) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)''',
                (ticket, project_id, tool, time.time(), resources.ram_mib, resources.cpu_slots,
                 resources.vram_mib, resources.gpu, pid, identity))
        return ticket

    def _reap(self, db):
        states = "SELECT * FROM queue WHERE state IN ('queued', 'running', 'draining')"
        for row in db.execute(states).fetchall():
            if row['state'] == 'draining':
                if not _alive(row['child_pid'], row['child_identity']):
                    db.execute("UPDATE queue SET state='interrupted', finished_at=? WHERE id=?",
                               (time.time(), row['id']))
                continue
            if _alive(row['owner_pid'], row['owner_identity']):
                continue
            if _alive(row['child_pid'], row['child_identity']):
                db.execute("UPDATE queue SET state='draining', reason='requester exited; native process remains' WHERE id=?",
                           (row['id'],))
                continue
            db.execute("UPDATE queue SET state='interrupted', reason='requester exited', finished_at=? WHERE id=?",
                       (time.time(), row['id']))

    def needs_gpu(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM queue WHERE state='queued' AND vram_mib>0 LIMIT 1").fetchone() is not None

    def reconcile(self):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._reap(db)

    def admit(self, ticket, capacity, known_gpu=False):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._reap(db)
            job = db.execute('SELECT * FROM queue WHERE id=?', (ticket,)).fetchone()
            if job is None or job['state'] != 'queued':
                raise OSError('Resource ticket is no longer queued')
            gpu_totals = {device: value.total for device, value in capacity.gpus.items()}
            if job['vram_mib'] and known_gpu and job['gpu'] not in gpu_totals:
                db.execute("UPDATE queue SET reason='waiting for GPU telemetry' WHERE id=?", (ticket,))
                return 'queued'
            if not _fits(job, capacity.cpu.total, capacity.ram.total, gpu_totals):
                reason = 'request exceeds host capacity or the requested GPU is unavailable'
                db.execute("UPDATE queue SET state='rejected', reason=?, finished_at=? WHERE id=?",
                           (reason, time.time(), ticket))
                return 'rejected'
            cpu, ram = capacity.cpu.free, capacity.ram.free
            gpu = {device: value.free for device, value in capacity.gpus.items()}
            for active in db.execute("SELECT * FROM queue WHERE state IN ('running', 'draining')"):
                cpu -= active['cpu_slots']
                ram -= active['ram_mib']
                if active['vram_mib'] and active['gpu'] in gpu:
                    gpu[active['gpu']] -= active['vram_mib']
            # Older feasible requests have priority. An infeasible request does not hold the lane.
            for older in db.execute("SELECT * FROM queue WHERE state='queued' AND position<? ORDER BY position",
                                    (job['position'],)):
                if not _fits(older, cpu, ram, gpu):
                    continue
                cpu -= older['cpu_slots']
                ram -= older['ram_mib']
                if older['vram_mib']:
                    gpu[older['gpu']] -= older['vram_mib']
            if not _fits(job, cpu, ram, gpu):
                db.execute("UPDATE queue SET reason='waiting for measured or reserved capacity' WHERE id=? AND reason IS NULL",
                           (ticket,))
                return 'queued'
            db.execute("UPDATE queue SET state='running', reason=NULL, admitted_at=? WHERE id=?",
                       (time.time(), ticket))
            return 'running'

    def child(self, ticket, pid):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE queue SET child_pid=?, child_identity=? WHERE id=? AND state='running'",
                       (pid, process_identity(pid), ticket))

    def finish(self, ticket, state, reason=None, return_code=None):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT child_pid, child_identity FROM queue WHERE id=?', (ticket,)).fetchone()
            if row and _alive(row['child_pid'], row['child_identity']):
                db.execute("UPDATE queue SET state='draining', reason='native process remains' WHERE id=?",
                           (ticket,))
                return
            db.execute("""UPDATE queue SET state=?, reason=?, return_code=?, finished_at=?
                          WHERE id=? AND state IN ('queued', 'running')""",
                       (state, reason, return_code, time.time(), ticket))


def tickets(root=None, limit=50):
    if type(limit) is not int or limit < 1:
        raise ValueError('Ticket limit must be positive')
    root = host_state() if root is None else Path(root)
    path = root / 'resource-queue-v1.sqlite3'
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='queue'").fetchone() is None:
            return []
        return [dict(row) for row in db.execute('''SELECT id, project_id, tool, state, reason,
            queued_at, admitted_at, finished_at, return_code, ram_mib, cpu_slots, vram_mib, gpu
            FROM queue ORDER BY position DESC LIMIT ?''', (limit,))]


def reconcile(root=None):
    root = host_state() if root is None else Path(root)
    if (root / 'resource-queue-v1.sqlite3').is_file():
        Queue(root).reconcile()


@dataclass
class Lease:
    ticket: str
    queue: Queue
    return_code: int | None = None

    def record_process(self, pid):
        self.queue.child(self.ticket, pid)


@contextmanager
def acquire(tool, resources=None, *, project_id=None):
    require_local_execution()
    resources = Resources() if resources is None else resources
    queue = Queue()
    capacity = snapshot(query_gpus=bool(resources.vram_mib) or queue.needs_gpu())
    if resources.vram_mib:
        device = resources.gpu or '0'
        resources = replace(resources, gpu=capacity.gpu_indices.get(device, device))
    known_gpu = resources.gpu in capacity.gpus
    lease = Lease(queue.submit(tool, resources, project_id), queue)
    state = 'queued'
    try:
        while state == 'queued':
            state = queue.admit(lease.ticket, capacity, known_gpu)
            if state == 'rejected':
                raise ResourceUnavailable(f'Resource ticket {lease.ticket} exceeds host capacity '
                                          'or the requested GPU is unavailable')
            if state == 'queued':
                time.sleep(0.5)
                capacity = snapshot(query_gpus=bool(resources.vram_mib) or queue.needs_gpu())
        yield lease
    except BaseException as exc:
        outcome = 'cancelled' if isinstance(exc, (GeneratorExit, KeyboardInterrupt)) else 'failed'
        queue.finish(lease.ticket, outcome, type(exc).__name__, lease.return_code)
        raise
    else:
        outcome = 'succeeded' if lease.return_code in (None, 0) else 'failed'
        queue.finish(lease.ticket, outcome, return_code=lease.return_code)


def run(tool, argv, *, resources=None, project_id=None, prelaunch=None, input=None,
        capture_output=False, timeout=None, check=False, **kwargs):
    """Like subprocess.run for native argv, with admission outside its runtime timeout."""
    if isinstance(argv, (str, bytes)) or not argv or kwargs.get('shell'):
        raise ValueError('Managed tools require an explicit native argv and no shell')
    if input is not None:
        if kwargs.get('stdin') is not None:
            raise ValueError('stdin and input may not both be used')
        kwargs['stdin'] = subprocess.PIPE
    else:
        kwargs.setdefault('stdin', subprocess.DEVNULL)
    if capture_output:
        if kwargs.get('stdout') is not None or kwargs.get('stderr') is not None:
            raise ValueError('stdout and stderr conflict with capture_output')
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if os.name != 'nt':
        kwargs['start_new_session'] = True
    with acquire(tool, resources, project_id=project_id) as lease:
        if prelaunch is not None:
            prelaunch()
        with subprocess.Popen(argv, **kwargs) as process:
            cleanup = process.kill if os.name == 'nt' else lambda: stop_group(process)
            try:
                lease.record_process(process.pid)
                if os.name == 'nt':
                    cleanup = attach_windows_job(process)
                stdout, stderr = process.communicate(input, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                cleanup()
                if os.name == 'nt':
                    try:
                        exc.stdout, exc.stderr = process.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.wait(timeout=3)
                else:
                    process.wait()
                lease.return_code = process.returncode
                exc.resource_ticket = lease.ticket
                raise
            finally:
                cleanup()
            lease.return_code = process.returncode
            if check and process.returncode:
                error = subprocess.CalledProcessError(process.returncode, argv, stdout, stderr)
                error.resource_ticket = lease.ticket
                raise error
            completed = subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
            completed.resource_ticket = lease.ticket
            return completed
