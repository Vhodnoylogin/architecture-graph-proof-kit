"""Test-only temporary directories that clean deep Windows Git fixtures."""
import os
import tempfile


class LongPathTemporaryDirectory(tempfile.TemporaryDirectory):
    @classmethod
    def _rmtree(cls, name, ignore_errors=False, repeated=False):
        if os.name == 'nt' and not name.startswith('\\\\?\\'):
            name = os.path.abspath(name)
            name = ('\\\\?\\UNC\\' + name[2:]) if name.startswith('\\\\') else ('\\\\?\\' + name)
        return super()._rmtree(name, ignore_errors=ignore_errors, repeated=repeated)
