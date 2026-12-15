"""Replay suspected overlaps and false passes without changing the checkout."""
import json
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd() / 'infrastructure/admin/tools/tests'))
import test_blind_design as old
import test_create_blind as new
import test_campaign_blind as campaign
import test_contracts as contracts
import test_projected_dependencies as projected


def outcome(cls, method):
    result = cls(method).run()
    if result.skipped or result.errors or result.testsRun != 1:
        raise RuntimeError((method, result.errors, result.skipped))
    return 'detected' if result.failures else 'survived'


def widening():
    original = old.test_interval.derive
    results = {}
    for field in [None, 'staleExpectations', 'newSamples', 'previous']:
        def mutate(*args, **kwargs):
            result = original(*args, **kwargs)
            if field and 'revision' in result:
                result['revision'][field] = None
            return result
        with patch.object(old.test_interval, 'derive', mutate):
            results[str(field)] = [outcome(old.BlindDesign, 'test_widen'),
                                   outcome(new.BlindDesign, 'test_widening_revises_expectations')]
    return results


def repeats():
    groups = []
    for name in ['test_impact_domain', 'test_scope_integrity', 'test_scope_observation']:
        calls = Counter()
        original = campaign.CampaignBlind.check_impact

        def record(self, *args):
            calls[json.dumps(args, sort_keys=True)] += 1
            return original(self, *args)

        with patch.object(campaign.CampaignBlind, 'check_impact', record):
            if outcome(campaign.CampaignBlind, name) != 'survived':
                raise RuntimeError(name)
        groups.append(calls)
    first, second, third = groups
    return [first.total(), second.total(), third.total(),
            ((first + second) & third).total(), (third - first - second).total()]


def descriptor():
    original = contracts.extensions.load
    calls = []

    def duplicate(journal, name):
        result = original(journal, name)
        calls.append((Path(journal) / 'extensions' / name / 'extension.json').read_bytes())
        return result

    name = 'test_descriptor_is_parsed_and_hashed_from_one_read'
    with patch.object(contracts.extensions, 'load', duplicate):
        status = outcome(contracts.Contracts, name)
    if not calls:
        raise RuntimeError('Unreached read')
    return status


def scope():
    name = 'test_other_roles_consumers_providers_and_keys_have_independent_pins'
    with patch.object(projected.product_plan, '_scope', return_value=None) as noop:
        status = outcome(projected.ProjectedDependencies, name)
        noop.assert_called_once()
    return status


if __name__ == '__main__':
    print(json.dumps(dict(widening=widening(), repeats=repeats(), descriptor=descriptor(), scope=scope())))
