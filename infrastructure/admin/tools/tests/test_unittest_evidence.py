"""Local measurement must distinguish the asserted contract from an unrelated failure."""
import ast
from importlib import import_module
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT/'infrastructure/deploy/tools'
sys.path.insert(0,str(TOOLS))
import unittest_evidence as audit


class AssertionEvidenceTests(unittest.TestCase):
    def test_decision_table(self):
        table = {('passed','targeted','passed','targeted'): 'detected',
                 ('passed','targeted','passed','passed'): 'diagnostic',
                 ('passed','passed','passed','passed'): 'survived'}
        for values in product(('passed','targeted','unresolved'),repeat=4):
            self.assertEqual(audit.classify(*values),table.get(values,'inconclusive'),values)

    def test_controls_have_a_unique_source_and_change_the_program(self):
        raw = b'x = 0\ny = 2\n'
        for edits in ([], [['x = 1','x = 0']], [['y = 2','y=2']], [['x = 0','x = 1\nprint(x)']],
                      [['x = 0','x = 1'],['x = 0','x = 2']]):
            with self.assertRaises(ValueError):
                audit.prepare(raw,edits)
        with self.assertRaises(ValueError):
            audit.prepare(raw*2,[['x = 0','x = 2']])

    def test_overlapping_assertions_and_dynamic_message_patterns_are_unsupported(self):
        for line in ("self.assertTrue(x); self.assertFalse(y)",
                     "with self.assertRaisesRegex(ValueError, pattern): pass"):
            tree = ast.parse('class Case:\n def test(self):\n  '+line)
            text = ast.unparse(next(n for n in ast.walk(tree) if isinstance(n,ast.Call)))
            with self.assertRaises(ValueError):
                audit.relax(audit.assertion(tree,'Case','test',text))

    def test_observations_with_ambiguous_or_modified_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve()/'stdout'
            out.write_bytes(b'AGPK_OBSERVATION={}\n'*2)
            run = dict(exitCode=0,stdout=str(out),stderr=str(out),
                       stdoutSha256=audit.digest(out),stderrSha256=audit.digest(out))
            self.assertEqual(audit._observation(run)['status'],'unresolved')
            out.write_bytes(b'')
            with self.assertRaises(ValueError):
                audit._observation(run)

    def test_tracked_controls_resolve_to_the_declared_graph_and_assertions(self):
        cases = audit.graph.parse((ROOT/'infrastructure/admin/knowledge/assertion-cases.json').read_bytes())
        topology = audit.graph.parse((ROOT/'docs/development/graph-snapshot.json').read_bytes())
        audit._validate(cases,topology)
        for row in cases['cases']:
            audit.prepare((ROOT/row['source']).read_bytes(),row['edits'])
            audit.assertion(ast.parse((ROOT/row['test']).read_bytes()),
                            *row['method'].split('.'), row['assertion'])
        with self.assertRaises(ValueError):
            audit._validate(cases,dict(topology, edges=[]))
        with self.assertRaises(ValueError):
            audit._validate(dict(cases,cases=cases['cases']*2),topology)

    def test_errors_skips_and_other_assertions_are_not_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            spec = dict(test='test_demo.py',source='app.py',imports=[],relax=False,
                        method='Demo.test_case',lines=[2],mutated=True,assertion='self.assertEqual(f(), 1)')
            for implementation,extra,expected in [
                ('return 1','','passed'),('return 0','','targeted'),
                ('raise AssertionError()','','unresolved'),('raise RuntimeError()','','unresolved'),
                ('return 1','self.skipTest("missing")','unresolved'),
                ('return 1','self.assertEqual(2, 1)','unresolved')]:
                (root/'app.py').write_text('def f():\n    '+implementation,encoding='utf8')
                (root/'test_demo.py').write_text('import unittest\nfrom app import f\n'
                    'class Demo(unittest.TestCase):\n    def test_case(self):\n'
                    '        self.assertEqual(f(), 1)\n        '+extra,encoding='utf8')
                process = subprocess.run([sys.executable,'-I','-B',str(TOOLS/'unittest_probe.py'),
                                          json.dumps(spec)],cwd=root,capture_output=True,timeout=30,
                                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                self.assertEqual(process.returncode,0,process.stderr)
                result = json.loads(process.stdout.split(b'AGPK_OBSERVATION=')[1])
                self.assertEqual(result['status'],expected,(extra,implementation,result))

    def test_clean_exact_product_checkout_survives_diagnostic_and_behavioral_controls(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,AGPK_HOST_STATE=str(root/'host'),
                                    GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1'))
        app = root/'repo'
        app.mkdir()

        def git(*args):
            return subprocess.run(['git',*args],cwd=app,capture_output=True,check=True,
                                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout

        git('init','-q')
        src = app/'calc.py'
        src.write_bytes(b"def positive(n):\n    if n < 1:\n        raise ValueError('positive required')\n")
        (app/'test_calc.py').write_bytes(b"import unittest\nfrom calc import positive\n"
            b"class Demo(unittest.TestCase):\n    def test_zero(self):\n"
            b"        with self.assertRaisesRegex(ValueError, 'positive'):\n            positive(0)\n")
        pins = app/'docs/development'
        pins.mkdir(parents=True)
        audit_graph = dict(product='calc',nodes=[dict(id='limit',kind='requirement'),
                             dict(id='validate',kind='feature')],edges=[dict(relation='specifies',
                             source_id='limit',target_id='validate')])
        (pins/'graph-snapshot.json').write_text(json.dumps(audit_graph),encoding='utf8')
        case = dict(id='zero',requirement='limit',feature='validate',fault='Allow zero',
                    test='test_calc.py',method='Demo.test_zero',source='calc.py',
                    assertion="self.assertRaisesRegex(ValueError, 'positive')",
                    edits=[['if n < 1:', 'if n < 0:']])
        other = dict(case,id='message',fault='Change detail only',
                     edits=[["raise ValueError('positive required')","raise ValueError('invalid')"]])
        spec = dict(product='calc',version=1,imports=[],cases=[case,other])
        (app/'cases.json').write_text(json.dumps(spec),encoding='utf8')
        git('add','.')
        git('-c','user.name=Test','-c','user.email=fixture@example.invalid','commit','-qm','Test')
        checkout = import_module('product-gate').Checkout(app)
        before = audit.digest(src)
        report = audit.measure(checkout,checkout.head(),'cases.json',root/'evidence')
        self.assertEqual([r['finding'] for r in report['cases']],['detected','diagnostic'])
        self.assertEqual(report['model']['status'],'not-run')
        self.assertFalse(report['acceptance'])
        out = root/'evidence'
        sha = audit.digest(out/'report.json')
        log = out/'message'/'control'/'stdout.log'
        log.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'output changed'):
            audit.verify_report(checkout,checkout.head(),'cases.json',out,sha)
        self.assertEqual(audit.digest(src),before)
        self.assertTrue(checkout.clean())
        with self.assertRaises(FileExistsError):
            audit.measure(checkout,checkout.head(),'cases.json',root/'evidence')
        src.write_bytes(b'pending')
        with self.assertRaises(ValueError):
            audit.measure(checkout,checkout.head(),'cases.json',root/'other')
        self.assertEqual(src.read_bytes(),b'pending')
