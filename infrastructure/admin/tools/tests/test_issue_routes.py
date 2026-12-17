"""Product routing and cross-repository sub-issue contracts, without network access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import graph_mirror as mirror


class Routes(unittest.TestCase):
    def setUp(self):
        self.nodes = [dict(id='group', kind='assignment', title='Parent'),
                      dict(id='fix', kind='defect', title='Child')]
        self.edges = [dict(source=name, relation='references', target='@graph/' + product)
                      for name, product in [('group', 'core'), ('fix', 'lib'), ('fix', 'core')]]
        self.edges.append(dict(source='fix', relation='part-of', target='group'))

    def routes(self, products=('core', 'lib'), baseline=()):
        return list(mirror.routes(dict(project='demo', nodes=self.nodes, edges=self.edges),
                                  set(baseline), set(products)))

    def test_one_issue_per_referenced_product(self):
        self.assertCountEqual([(r['subject'], r['product']) for r in self.routes()],
                              [('group', 'core'), ('fix', 'lib'), ('fix', 'core')])

    def test_all_children_before_parent(self):
        self.assertEqual([r['subject'] for r in self.routes()], ['fix', 'fix', 'group'])

    def test_part_of_identifies_parent_subject(self):
        self.assertEqual([r['parent'] for r in self.routes()], ['group', 'group', None])

    def test_full_scope_kept_in_each_projection(self):
        self.assertEqual([sorted(r['products']) for r in self.routes() if r['subject'] == 'fix'],
                         [['core', 'lib'], ['core', 'lib']])

    def test_identity_stable_with_reordered_edges(self):
        def identities():
            return {(r['subject'], r['product']): r['uuid'] for r in self.routes()}
        expected = identities()
        self.edges.reverse()
        self.assertEqual(identities(), expected)

    def test_no_partial_projection(self):
        self.assertNotIn('fix', [r['subject'] for r in self.routes(products=['core'])])

    def test_baseline_omitted(self):
        self.assertNotIn('fix', [r['subject'] for r in self.routes(baseline=['fix'])])

    def test_private_omitted(self):
        self.nodes[1]['private'] = True
        self.assertNotIn('fix', [r['subject'] for r in self.routes()])

    def test_side_of_does_not_create_parent(self):
        self.edges[-1]['relation'] = 'side-of'
        self.assertEqual([r['parent'] for r in self.routes()], [None] * 3)

    def test_cycle_rejected(self):
        self.edges.append(dict(source='group', relation='part-of', target='fix'))
        with self.assertRaises(ValueError):
            self.routes()

    def test_two_parents_rejected(self):
        self.nodes.append(dict(id='other', kind='assignment', title='Other'))
        self.edges.extend([dict(source='other', relation='references', target='@graph/lib'),
                           dict(source='fix', relation='part-of', target='other')])
        with self.assertRaises(ValueError):
            self.routes()


class Repository(mirror.GitHub):
    def __init__(self, name, number, db_id):
        super().__init__('demo/' + name)
        self.issue = dict(number=number, id=db_id, node_id='I_' + name,
                          html_url=f'https://github.com/demo/{name}/issues/{number}')
        self.children = []
        self.posts = []
        self.persist = True

    def binding(self):
        return dict(url=self.issue['html_url'], object=self.issue['node_id'])

    def api(self, path='', method='GET', data=None, pages=False):
        route = '/issues/' + str(self.issue['number'])
        if path == route and method == 'GET':
            return self.issue.copy()
        if path == route + '/sub_issues':
            if method == 'GET' and pages:
                return list(self.children)
            if method == 'POST':
                self.posts.append(data)
                if self.persist:
                    self.children.append(self.child.issue.copy())
                return self.issue.copy()
        raise AssertionError((self.repository, path, method, pages))


class Attachment(unittest.TestCase):
    def setUp(self):
        self.parent = Repository('core', 42, 111)
        self.child = self.parent.child = Repository('lib', 42, 222)
        self.p = self.parent.binding()
        self.c = self.child.binding()

    def attach(self):
        self.parent.attach(self.p, self.c, self.child)

    def test_uses_global_child_id(self):
        self.attach()
        self.assertEqual(self.parent.posts[0]['sub_issue_id'], 222)

    def test_never_requests_reparenting(self):
        self.attach()
        self.assertFalse(self.parent.posts[0].get('replace_parent', False))

    def test_replay_does_not_post_twice(self):
        self.attach()
        self.attach()
        self.assertEqual(len(self.parent.posts), 1)

    def test_post_response_alone_is_insufficient(self):
        self.parent.persist = False
        with self.assertRaises(ValueError):
            self.attach()

    def test_replaced_parent_rejected(self):
        self.parent.issue['node_id'] = 'I_replacement'
        with self.assertRaises(ValueError):
            self.attach()

    def test_replaced_child_rejected(self):
        self.child.issue['node_id'] = 'I_replacement'
        with self.assertRaises(ValueError):
            self.attach()
