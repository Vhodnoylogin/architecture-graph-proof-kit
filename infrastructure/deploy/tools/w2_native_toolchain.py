"""Resolve and pin the local x64 MSVC tools used by enrolled W2 native checks."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def _digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _direct(path):
    return path.is_absolute() and path.resolve() == path and path.is_file()


def resolve():
    if os.name != 'nt':
        raise ValueError('The registered native profile uses the local Windows x64 MSVC toolchain')
    system32 = Path(os.environ['SystemRoot']) / 'System32'
    cmd = system32 / 'cmd.exe'
    finder = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    if not _direct(cmd) or not _direct(finder):
        raise ValueError('The local Microsoft Visual Studio Installer or Windows command processor is unavailable')
    environment = dict(os.environ)
    environment['PATH'] = os.pathsep.join((str(system32), str(system32.parent)))
    for key in tuple(environment):
        if key in {'CL', '_CL_', 'LINK', '_LINK_', 'INCLUDE', 'LIB', 'LIBPATH'} or key.startswith('VSCMD_'):
            environment.pop(key)
    options = dict(env=environment, cwd=system32, stdin=subprocess.DEVNULL, capture_output=True,
                   timeout=45, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    installation = subprocess.run([str(finder), '-latest', '-products', '*', '-requires',
                                  'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                                  '-utf8', '-property', 'installationPath'], **options).stdout.decode('utf-8-sig').strip()
    if not installation or not Path(installation).is_absolute():
        raise ValueError('Install the x64 MSVC C++ tools to run this native project procedure')
    install = Path(installation)
    setup = install / 'VC/Auxiliary/Build/vcvars64.bat'
    if not _direct(setup) or any(char in str(setup) for char in '"%!\r\n'):
        raise ValueError('The local MSVC x64 environment setup is indirect or invalid')
    # cmd /s /c has its own outer-quote rules. This path comes from the installed VS registry.
    line = f'"{cmd}" /d /v:off /u /s /c ""{setup}" >nul && set"'
    result = subprocess.run(line, executable=str(cmd), **options).stdout.decode('utf-16-le')
    configured = {}
    for entry in result.splitlines():
        key, sep, value = entry.partition('=')
        if sep and key:
            configured[key.upper()] = value
    paths = configured.get('PATH', '')
    binaries = {}
    for key, name in (('compiler', 'cl.exe'), ('linker', 'link.exe')):
        location = shutil.which(name, path=paths)
        if not location:
            raise ValueError('The MSVC x64 environment did not resolve ' + name)
        path = Path(location)
        if (not _direct(path) or not path.is_relative_to(install / 'VC/Tools/MSVC')
                or tuple(part.lower() for part in path.parts[-3:-1]) != ('hostx64', 'x64')):
            raise ValueError('The resolved tool is outside the installed x64 MSVC tool directory')
        binaries[key] = path
    if binaries['compiler'].parent != binaries['linker'].parent:
        raise ValueError('The native compiler and linker must belong to the same MSVC release')
    identity = {'family': 'msvc-x64', 'compilerSha256': _digest(binaries['compiler']),
                'linkerSha256': _digest(binaries['linker'])}
    # Only export the paths needed by the reviewed build. A terminal's CL/LINK switches are excluded.
    env = {key: configured[key] for key in ('PATH', 'INCLUDE', 'LIB', 'LIBPATH') if key in configured}
    env['NoDefaultCurrentDirectoryInExePath'] = '1'
    return identity, env


def checked(pin):
    if (not isinstance(pin, dict) or pin.keys() != {'family', 'compilerSha256', 'linkerSha256'}
            or pin['family'] != 'msvc-x64'
            or any(not isinstance(pin[key], str) or not re.fullmatch('[a-f0-9]{64}', pin[key])
                   for key in ('compilerSha256', 'linkerSha256'))):
        raise ValueError('Use the native-toolchain compiler and linker digests for this W2 procedure')
    actual, environment = resolve()
    if pin != actual:
        raise ValueError('The installed MSVC compiler or linker differs from the proved procedure')
    return environment


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import project_adapter

    repo, project, expected, kind, encoded = sys.argv[1:]
    pin, manifest, files = project_adapter.read(Path(repo), project)
    if expected != pin['sha256'] or kind not in manifest['procedures'] or 'procedure.py' not in files:
        raise ValueError('The native procedure differs from the selected project extension')
    env = dict(os.environ)
    toolchain = json.loads(encoded)
    if toolchain is not None:
        for key in ('CL', '_CL_', 'LINK', '_LINK_', 'INCLUDE', 'LIB', 'LIBPATH'):
            env.pop(key, None)
        env.update(checked(toolchain))
    return subprocess.run([sys.executable, '-I', '-B', '-', kind], input=files['procedure.py'],
                          env=env, timeout=280, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).returncode


if __name__ == '__main__':
    raise SystemExit(main())
