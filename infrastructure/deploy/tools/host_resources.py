"""Local operating-system capacity and process identity probes for the AGPK queue."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

MIB = 1024 * 1024


@dataclass(frozen=True)
class Capacity:
    total: int
    free: int


@dataclass(frozen=True)
class Snapshot:
    cpu: Capacity
    ram: Capacity
    gpus: dict[str, Capacity]
    gpu_indices: dict[str, str]


def _windows_memory():
    import ctypes
    from ctypes import wintypes

    class Memory(ctypes.Structure):
        _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD),
                    *[(name, ctypes.c_ulonglong) for name in
                      ('total', 'available', 'page_total', 'page_available',
                       'virtual_total', 'virtual_available', 'virtual_extended')]]

    value = Memory()
    value.length = ctypes.sizeof(value)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):
        raise OSError('Windows physical memory status is unavailable')
    return Capacity(value.total // MIB, value.available // MIB)


def _read_command(argv):
    return subprocess.check_output(argv, encoding='utf-8', errors='replace',
                                   stderr=subprocess.DEVNULL, timeout=3,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)


def _memory():
    if os.name == 'nt':
        return _windows_memory()
    if sys.platform == 'darwin':
        total = int(_read_command(['/usr/sbin/sysctl', '-n', 'hw.memsize']))
        stats = _read_command(['/usr/bin/vm_stat'])
        unit = int(re.search(r'page size of (\d+) bytes', stats)[1])
        values = {key: int(value) for key, value in re.findall(r'(?m)^([^:\n]+):\s*(\d+)\.$', stats)}
        available = (values['Pages free'] + values.get('Pages speculative', 0)) * unit
        return Capacity(total // MIB, available // MIB)
    info = dict(re.findall(r'(?m)^(MemTotal|MemAvailable):\s+(\d+)\s+kB',
                           Path('/proc/meminfo').read_text(encoding='ascii')))
    return Capacity(int(info['MemTotal']) // 1024, int(info['MemAvailable']) // 1024)


def _cpu_ticks():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        values = [wintypes.FILETIME() for _ in range(3)]
        if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(value) for value in values)):
            raise OSError('Windows CPU status is unavailable')
        idle, kernel, user = [(value.dwHighDateTime << 32) | value.dwLowDateTime for value in values]
        return idle, kernel + user
    if sys.platform == 'darwin':
        import ctypes

        kernel = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
        values = (ctypes.c_uint * 4)()
        count = ctypes.c_uint(len(values))
        if kernel.host_statistics(kernel.mach_host_self(), 3, values, ctypes.byref(count)):
            raise OSError('macOS CPU status is unavailable')
        return values[2], sum(values)
    with Path('/proc/stat').open(encoding='ascii') as stats:
        times = list(map(int, stats.readline().split()[1:9]))
    return times[3] + times[4], sum(times)


def _cpu():
    total = getattr(os, 'process_cpu_count', os.cpu_count)() or 1
    if hasattr(os, 'sched_getaffinity'):
        total = min(total, len(os.sched_getaffinity(0)))
    idle_before, total_before = _cpu_ticks()
    time.sleep(0.05)
    idle_after, total_after = _cpu_ticks()
    fraction = (idle_after - idle_before) / max(1, total_after - total_before)
    # Reserve requested slots separately. Rounding accommodates a one-core host's own brief probe.
    return Capacity(total, min(total, max(0, round(total * fraction))))


def _gpus():
    executable = shutil.which('nvidia-smi')
    if not executable:
        return {}, {}
    try:
        rows = _read_command([executable, '--query-gpu=index,uuid,memory.total,memory.free',
                              '--format=csv,noheader,nounits'])
    except (OSError, subprocess.SubprocessError):
        return {}, {}
    capacities, indices = {}, {}
    for row in rows.splitlines():
        cells = [cell.strip() for cell in row.split(',')]
        if len(cells) == 4 and cells[2].isdigit() and cells[3].isdigit():
            index, uuid, total, free = cells
            indices[index] = uuid
            capacities[uuid] = Capacity(int(total), int(free))
    return capacities, indices


def snapshot(query_gpus=False):
    gpus, indices = _gpus() if query_gpus else ({}, {})
    return Snapshot(_cpu(), _memory(), gpus, indices)


def process_identity(pid):
    """An existing PID's start token, or None once its process has exited."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        kernel.WaitForSingleObject.argtypes = wintypes.HANDLE, wintypes.DWORD
        handle = kernel.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not handle:
            return '?' if ctypes.get_last_error() == 5 else None
        try:
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return None
            values = [wintypes.FILETIME() for _ in range(4)]
            if kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
                creation = values[0]
                return str((creation.dwHighDateTime << 32) | creation.dwLowDateTime)
            return '?'
        finally:
            kernel.CloseHandle(handle)
    if sys.platform.startswith('linux'):
        try:
            fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
            return fields[19] if fields[0] != 'Z' else None
        except FileNotFoundError:
            return None
        except (PermissionError, IndexError):
            return '?'
    try:
        os.kill(pid, 0)
        return '?'
    except ProcessLookupError:
        return None
    except PermissionError:
        return '?'


def stop_group(process):
    """Clean up the POSIX group started for one finite managed command."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def attach_windows_job(process):
    """Return a callback that closes a kill-on-close Windows Job Object."""
    import ctypes
    from ctypes import wintypes

    class BasicLimit(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_longlong), ('job_time', ctypes.c_longlong),
                    ('flags', wintypes.DWORD), ('min_working', ctypes.c_size_t),
                    ('max_working', ctypes.c_size_t), ('active_processes', wintypes.DWORD),
                    ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD),
                    ('schedule', wintypes.DWORD)]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [('basic', BasicLimit), ('io', ctypes.c_ulonglong * 6),
                    ('memory', ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = wintypes.LPVOID, wintypes.LPCWSTR
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    kernel.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimit()
    limits.basic.flags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, int(process._handle))):
        code = ctypes.get_last_error()
        kernel.CloseHandle(job)
        if process.poll() is not None:
            return lambda: None
        if code != 5:
            raise ctypes.WinError(code)

        # Some clients run inside a Windows Job Object that disallows a nested job.
        def stop_tree():
            if process.poll() is None:
                taskkill = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32' / 'taskkill.exe'
                try:
                    _read_command([str(taskkill), '/PID', str(process.pid), '/T', '/F'])
                except (OSError, subprocess.SubprocessError):
                    process.kill()

        return stop_tree

    def close():
        nonlocal job
        if job is not None:
            kernel.CloseHandle(job)
            job = None

    return close
