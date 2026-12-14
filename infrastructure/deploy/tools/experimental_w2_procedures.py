"""Disabled prototype: plan-defined W2 procedures, never a shell interface.

The caller MUST authenticate the session and the exact proved plan, verify this
descriptor against the plan proof, and revalidate both before execution and
before issuing a receipt. Merely calling this module confers no authority.
The product's tests execute with the user's OS permissions: this is not a sandbox.
"""
from hashlib import sha256
import re
import sys
from pathlib import PurePosixPath


_MODULE = re.compile(r'test_[a-zA-Z][a-zA-Z0-9_]{0,95}\Z')
_DIGEST = re.compile(r'[a-f0-9]{64}\Z')
_RUNNER = (
    "import sys,unittest;sys.path.insert(0,sys.argv[1]);"
    "s=unittest.defaultTestLoader.loadTestsFromNames(sys.argv[2:]);"
    "n=s.countTestCases();r=unittest.TextTestRunner(verbosity=2).run(s);"
    "sys.exit(0 if n and r.wasSuccessful() else 1)"
)


def python_unittest(spec, checkout, commit, *, product, stage, acceptance=None):
    """Bind a declarative test selection and pinned scripts to an exact tree.

    This does not validate a plan or establish that a test is adequate. In
    particular, imported product code and dependencies also run with user rights.
    """
    fields = {'version', 'kind', 'product', 'stage', 'modules', 'runnerPins'}
    if isinstance(spec, dict) and 'directory' in spec:
        fields.add('directory')
    if stage == 'acceptance':
        fields.add('acceptance')
    if not isinstance(spec, dict) or set(spec) != fields:
        raise ValueError('Invalid W2 procedure descriptor')
    if type(spec['version']) is not int or spec['version'] != 1 or spec['kind'] != 'python-unittest':
        raise ValueError('Unsupported W2 procedure')
    if spec['product'] != product or stage not in ('test', 'acceptance') or spec['stage'] != stage:
        raise ValueError('The W2 procedure belongs to another product or stage')
    if stage == 'acceptance' and (not isinstance(acceptance, dict) or acceptance.get('status') != 'required'
                                  or spec['acceptance'] != acceptance):
        raise ValueError('The acceptance procedure does not identify the proved scenario and criteria')
    if not isinstance(commit, str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', commit):
        raise ValueError('An exact product commit is required')
    modules = spec['modules']
    pins = spec['runnerPins']
    directory = spec.get('directory', '.')
    if not isinstance(directory, str) or not directory or '\\' in directory:
        raise ValueError('Use an explicit checkout-relative test directory')
    if directory != '.':
        parts = PurePosixPath(directory).parts
        if (not parts or PurePosixPath(directory).is_absolute() or '/'.join(parts) != directory
                or len(parts) > 12 or any(not re.fullmatch(r'[A-Za-z0-9_-]+', part) for part in parts)):
            raise ValueError('Use an explicit checkout-relative test directory')
    if (not isinstance(modules, list) or not 1 <= len(modules) <= 32
            or any(not isinstance(name, str) or not _MODULE.fullmatch(name) for name in modules)
            or len({name.casefold() for name in modules}) != len(modules)):
        raise ValueError('Select one to 32 distinct top-level test modules')
    prefix = '' if directory == '.' else directory + '/'
    if not isinstance(pins, dict) or set(pins) != {prefix + name + '.py' for name in modules}:
        raise ValueError('Pin each selected test module exactly once')
    for name, digest in pins.items():
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise ValueError('Invalid test module digest')
        blob = checkout.run('cat-file', 'blob', commit + ':' + name).stdout
        if sha256(blob).hexdigest() != digest:
            raise ValueError('A selected test module differs from the proved plan')
    return [sys.executable, '-I', '-B', '-c', _RUNNER, directory, *modules]
