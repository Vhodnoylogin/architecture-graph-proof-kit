"""Conflict previews do not publish or silently discard neighboring rows."""
import copy
from pathlib import Path
import sys
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
from experimental_row_merge_preview import preview, reconcile


class RowMergePreviewTests(unittest.TestCase):
    def setUp(self):
        self.keys={'dependency_nodes':['id'],'dependency_edges':['relation','source_id','target_id'],'journal':['id']}
        self.base={'dependency_nodes':[], 'dependency_edges':[], 'journal':[]}
        self.incoming={'dependency_nodes':[{'id':'a','payload':'A'}], 'dependency_edges':[], 'journal':[]}
        self.working={'dependency_nodes':[{'id':'b','payload':'neighbor'}], 'dependency_edges':[],
                      'journal':[{'id':1,'subject':'other draft'}]}

    def test_independent_rows_and_tables_are_compatible_without_mutation(self):
        before=copy.deepcopy(self.working)
        result=preview(self.base,self.incoming,self.working,self.keys)
        self.assertEqual(result['status'],'compatible-preview')
        self.assertFalse(result['published'])
        self.assertEqual(before,self.working)

    def test_same_id_with_different_content_conflicts(self):
        self.working['dependency_nodes'].append({'id':'a','payload':'different'})
        result=preview(self.base,self.incoming,self.working,self.keys)
        self.assertEqual(result['status'],'conflict')
        self.assertEqual(result['conflictingRows']['dependency_nodes'],1)

    def test_missing_table_and_duplicate_primary_key_fail_closed(self):
        without_journal={key:value for key,value in self.working.items() if key!='journal'}
        with self.assertRaisesRegex(ValueError,'every table'):
            preview(self.base,self.incoming,without_journal,self.keys)
        self.working['dependency_nodes'].append({'id':'b','payload':'collision'})
        with self.assertRaisesRegex(ValueError,'duplicate primary keys'):
            preview(self.base,self.incoming,self.working,self.keys)


class RowReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.specs = {'nodes': {'fields': ('id', 'value'), 'keys': (('id',),)},
                      'runs': {'fields': ('folder', 'id'), 'keys': (('folder',), ('id',))}}
        self.base = {'nodes': [], 'runs': []}
        self.incoming = {'nodes': [{'id': 'mine', 'value': 'session'}], 'runs': [{'folder': 'mine', 'id': 1}]}
        self.saved = {'nodes': [{'id': 'saved', 'value': 'other session'}], 'runs': []}
        self.working = {'nodes': [*self.saved['nodes'], {'id': 'draft', 'value': 'neighbor'}],
                        'runs': [{'folder': 'draft', 'id': 2}]}

    def test_additive_merge_preserves_neighbor_dirty_rows_without_committing_them(self):
        original = copy.deepcopy((self.base, self.incoming, self.saved, self.working))
        result = reconcile(*original, self.specs)
        self.assertEqual({row['id'] for row in result['saved']['nodes']}, {'mine', 'saved'})
        self.assertEqual({row['id'] for row in result['working']['nodes']}, {'mine', 'saved', 'draft'})
        self.assertEqual(result['saved']['runs'], [{'folder': 'mine', 'id': 1}])
        self.assertEqual({row['id'] for row in result['working']['runs']}, {1, 2})
        self.assertEqual(original, (self.base, self.incoming, self.saved, self.working))
        self.assertFalse(result['published'])

    def test_identical_dirty_row_is_never_attributed_to_session(self):
        self.working['nodes'].append({'id': 'mine', 'value': 'session'})
        with self.assertRaisesRegex(ValueError, 'unsaved shared row'):
            reconcile(self.base, self.incoming, self.saved, self.working, self.specs)

    def test_saved_collision_and_secondary_unique_dirty_collision_are_refused(self):
        self.saved['nodes'].append({'id': 'mine', 'value': 'different'})
        self.working['nodes'].append({'id': 'mine', 'value': 'different'})
        with self.assertRaisesRegex(ValueError, 'saved shared row'):
            reconcile(self.base, self.incoming, self.saved, self.working, self.specs)
        self.saved['nodes'].pop(); self.working['nodes'].pop()
        self.working['runs'][0]['id'] = 1
        with self.assertRaisesRegex(ValueError, 'duplicate primary or unique key'):
            reconcile(self.base, self.incoming, self.saved, self.working, self.specs)

    def test_replay_after_same_committed_result_is_idempotent(self):
        first = reconcile(self.base, self.incoming, self.saved, self.working, self.specs)
        again = reconcile(self.base, self.incoming, first['saved'], first['working'], self.specs)
        self.assertEqual(first, again)

    def test_incomplete_table_or_row_refused(self):
        del self.working['runs']
        with self.assertRaisesRegex(ValueError, 'complete matching snapshots'):
            reconcile(self.base, self.incoming, self.saved, self.working, self.specs)
        self.working['runs'] = []; self.incoming['nodes'][0]['extra'] = True
        with self.assertRaisesRegex(ValueError, 'exact complete schema'):
            reconcile(self.base, self.incoming, self.saved, self.working, self.specs)


if __name__=='__main__':
    unittest.main()
