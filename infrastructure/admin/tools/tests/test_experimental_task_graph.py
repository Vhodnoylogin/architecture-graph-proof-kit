"""Pre-plan task scaffolding cannot modify or attach to a neighboring product."""
from pathlib import Path
import copy
import sys
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import dependency_graph as graph
import experimental_task_graph as task_graph


class TaskGraphScopeTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [graph.node_row(x) for x in [
            {'id':'alpha','kind':'product','payload':{'title':'A','repository':'https://example.invalid/a/a'}},
            {'id':'beta','kind':'product','payload':{'title':'B','repository':'https://example.invalid/b/b'}},
            {'id':'beta-feature','kind':'feature','payload':{'title':'B feature','state':'planned'}},
        ]]
        self.edges = [{'relation':'belongs-to','source_id':'beta-feature','target_id':'beta'}]
        self.edit = {'version':1,'nodes':[
            {'id':'alpha-feature','kind':'feature','payload':{'title':'A feature','state':'planned'}},
            {'id':'req','kind':'requirement','payload':{'entry':'example'}},
            {'id':'contract','kind':'contract','payload':{'title':'Contract','path':'knowledge/contract.json'}},
            {'id':'obligation','kind':'obligation','payload':{'entry':'obligation'}},
        ],'edges':[
            {'relation':'belongs-to','source_id':'alpha-feature','target_id':'alpha'},
            {'relation':'specifies','source_id':'req','target_id':'alpha-feature'},
            {'relation':'defines','source_id':'req','target_id':'contract'},
            {'relation':'checked-by','source_id':'contract','target_id':'obligation'},
        ]}

    def test_new_product_scaffolding_is_additive(self):
        nodes, edges = task_graph.scoped_edit(self.nodes, self.edges, 'alpha', self.edit)
        self.assertEqual(len(nodes), len(self.nodes) + 4)
        self.assertEqual(len(edges), len(self.edges) + 4)
        self.assertTrue(set(map(graph.edge_key, self.edges)) <= set(map(graph.edge_key, edges)))

    def test_other_product_and_existing_row_cannot_be_changed(self):
        self.edit['edges'][1]['target_id'] = 'beta-feature'
        with self.assertRaisesRegex(ValueError, 'within this product'):
            task_graph.scoped_edit(self.nodes, self.edges, 'alpha', self.edit)
        self.edit['edges'][1]['target_id'] = 'alpha-feature'
        self.edit['nodes'][0]['id'] = 'beta-feature'
        with self.assertRaisesRegex(ValueError, 'must be new'):
            task_graph.scoped_edit(self.nodes, self.edges, 'alpha', self.edit)

    def test_draft_payload_order_is_canonical_but_a_value_change_is_not(self):
        reordered=copy.deepcopy(self.edit)
        reordered['nodes'][0]['payload']={'state':'planned','title':'A feature'}
        expected=task_graph.scoped_edit(self.nodes,self.edges,'alpha',self.edit)
        self.assertEqual(expected,task_graph.scoped_edit(self.nodes,self.edges,'alpha',reordered))
        reordered['nodes'][0]['payload']['title']='Changed feature'
        self.assertNotEqual(expected,task_graph.scoped_edit(self.nodes,self.edges,'alpha',reordered))


if __name__ == '__main__':
    unittest.main()
