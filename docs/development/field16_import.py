import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
from product_test_efficacy import _IMPORT

with TemporaryDirectory(prefix='import checks ') as tmp:
    root=Path(tmp)
    (root/'pkg').mkdir()
    for path in ['pkg/paths.py','paths.py']:
        source=root/path
        source.write_bytes(b'import missing_local_module_123\r\n')
        def probe():
            return subprocess.run([sys.executable,'-I','-B','-c',_IMPORT,path[:-3].replace('/','.'),path],
                cwd=root,capture_output=True)
        assert b'ModuleNotFoundError' in probe().stderr
        source.write_bytes(b'answer=42\r\n')
        result=probe()
        assert result.returncode==0 and result.stdout.strip()==b'AGPK_PARENT_IMPORTED'
        print('PASS',path)
