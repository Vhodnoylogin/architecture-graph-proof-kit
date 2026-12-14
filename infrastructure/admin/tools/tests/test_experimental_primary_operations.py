"""The experiment is disabled unless its protected local flag matches exactly."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import experimental_primary_operations as operation


class ExperimentalFlagTests(unittest.TestCase):
    def test_missing_wrong_project_and_boolean_version_do_not_enable(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            repo = root / 'journal'
            repo.mkdir()
            self.assertFalse(operation.enabled(repo, 'demo'))
            flag = root / 'local/agpk-experiments/primary-plan.json'
            flag.parent.mkdir(parents=True)
            valid = {'version': 1, 'project': 'demo', 'mode': 'non-admitting-primary-plan'}
            for value in ({**valid, 'project':'other'}, {**valid, 'version':True},
                          {**valid, 'mode':'production'}, {**valid, 'extra':True}):
                flag.write_text(json.dumps(value), encoding='utf8')
                self.assertFalse(operation.enabled(repo, 'demo'))
            flag.write_text(json.dumps(valid), encoding='utf8')
            self.assertTrue(operation.enabled(repo, 'demo'))


if __name__ == '__main__':
    unittest.main()
