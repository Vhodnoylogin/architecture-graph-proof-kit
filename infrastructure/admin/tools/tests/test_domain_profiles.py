"""Independent acceptance controls for development-time domain profiles."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domain_profiles import compose
from project_architecture import compile_profile


def procedure(action):
    return dict(state='adopted', after=[], action=action, check='Review the recorded result.')


def journal():
    return dict(api=1, project='book', procedures={'scope': procedure('Check local scope.')})


def profile(version=1):
    return dict(id='writing', version=version, purpose='Preserve consistency.',
                procedures={'timeline': procedure('Check dates.')})


def initial(version=1):
    # A journal and lock survive a process boundary. Do not share Python objects.
    return json.loads(json.dumps(compose(journal(), [profile(version)])))


class DomainProfiles(unittest.TestCase):
    def test_new_step_requires_adoption(self):
        self.assertEqual(initial()['document']['procedures']['timeline']['state'], 'proposed')

    def test_runtime_keeps_only_existing_active_procedures(self):
        raw = json.dumps(initial()['document']).encode()
        self.assertEqual(compile_profile(raw, 'book')['active'], ['scope'])

    def test_disjoint_profiles_compose(self):
        extra = dict(id='editor', version=1, purpose='Proofread.',
                     procedures={'spelling': procedure('Check spelling.')})
        result = compose(journal(), [profile(), extra])
        self.assertEqual(set(result['document']['procedures']), {'timeline', 'spelling', 'scope'})

    def test_different_profiles_cannot_claim_one_name(self):
        extra = dict(id='historian', version=1, purpose='Check sources.',
                     procedures={'timeline': procedure('Check sources.')})
        with self.assertRaises(ValueError):
            compose(journal(), [profile(), extra])

    def test_refresh_retains_local_edit(self):
        first = initial()
        doc = first['document']
        doc['procedures']['timeline']['action'] = 'Check chapter dates.'
        updated = compose(doc, [profile()], previous=first['lock'])
        self.assertEqual(updated['document']['procedures']['timeline']['action'], 'Check chapter dates.')

    def test_divergent_edit_requires_resolution(self):
        first = initial()
        doc = first['document']
        doc['procedures']['timeline']['action'] = 'Check chapter dates.'
        newer = profile(2)
        newer['procedures']['timeline']['action'] = 'Check publication dates.'
        with self.assertRaises(ValueError):
            compose(doc, [newer], previous=first['lock'])

    def test_version_cannot_move_backwards(self):
        first = initial(2)
        with self.assertRaises(ValueError):
            compose(first['document'], [profile()], previous=first['lock'])

    def test_upstream_cannot_delete_adopted_step(self):
        first = initial()
        doc = first['document']
        doc['procedures']['timeline']['state'] = 'adopted'
        newer = profile(2)
        newer['procedures'] = {'calendar': procedure('Check calendar.')}
        with self.assertRaises(ValueError):
            compose(doc, [newer], previous=first['lock'])

    def test_reject_cycle_before_issuing_journal(self):
        cyclic = profile()
        cyclic['procedures']['timeline']['after'] = ['timeline']
        with self.assertRaises(ValueError):
            compose(journal(), [cyclic])

    def test_boolean_is_not_a_version(self):
        with self.assertRaises(ValueError):
            compose(journal(), [profile(True)])

    def test_same_version_cannot_change_body(self):
        first = initial()
        altered = profile()
        altered['procedures']['timeline']['check'] = 'Verify chapter order.'
        with self.assertRaises(ValueError):
            compose(first['document'], [altered], previous=first['lock'])

    def test_damaged_lock_is_rejected(self):
        first = initial()
        first['lock']['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            compose(first['document'], [profile()], previous=first['lock'])

    def test_new_version_cannot_replace_an_adopted_body(self):
        first = initial()
        first['document']['procedures']['timeline']['state'] = 'adopted'
        newer = profile(2)
        newer['procedures']['timeline']['action'] = 'Compare dates.'
        with self.assertRaises(ValueError):
            compose(first['document'], [newer], previous=first['lock'])

    def test_unmodified_proposal_updates_without_adoption(self):
        first = initial()
        newer = profile(2)
        newer['procedures']['timeline']['action'] = 'Compare dates.'
        result = compose(first['document'], [newer], previous=first['lock'])
        self.assertEqual(result['document']['procedures']['timeline'],
                         dict(procedure('Compare dates.'), state='proposed'))
