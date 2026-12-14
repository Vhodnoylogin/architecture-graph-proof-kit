"""Session writes allocate from the session config, not the importing hook's cwd."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json,sqlite3,sys,unittest

REPO=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(REPO/'infrastructure/admin/tools'),str(REPO/'infrastructure/deploy/tools')]
import decision_store,ledger


class SessionIdScopeTests(unittest.TestCase):
    def test_explicit_session_local_range_overrides_importing_source(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';session=root/'session';source.mkdir();session.mkdir()
            (source/'paths.json').write_text(json.dumps({'idPrefix':1000000000001}))
            (session/'paths.json').write_text(json.dumps({'idPrefix':1000000000002}))
            con=sqlite3.connect(':memory:');ledger.ensure(con)
            with patch.object(ledger,'P',SimpleNamespace(local=source)):
                def insert(con,table,columns,values,tail=''):
                    return ledger.insert_row(con,table,columns,values,tail,local=session)
                decision=decision_store.create(con,insert,at='now',text='fixture',goal='task',scope='product',ref='fixture',actor='fixture')
            event=con.execute('SELECT id FROM decision_events WHERE decisionId=?',(decision,)).fetchone()[0]
            self.assertEqual(decision,1000000000002*10**6+1)
            self.assertEqual(event,1000000000002*10**6+1)
            con.close()


if __name__=='__main__':unittest.main()
