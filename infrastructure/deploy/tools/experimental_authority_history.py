"""Disabled historical byte-integrity replay; never an authority or admission proof."""
from hashlib import sha256
from importlib import import_module
import json

import assignment_source
import dependency_graph as graph
from layout import project_relative
import owner_baseline_preserve
from package_runtime import snapshot_members
from product_authority import REQUIREMENTS
import product_plan


def verify(repo, project, revision, receipt_path, *, sessions, quote, supporting_quotes=()):
    """Recheck saved source and input bytes without the originating live session.

    A local Git file is not a signed issuance and source text is not semantic approval.
    This function must not grant admission or certify an owner pin's provenance.
    """
    cli = import_module('dependency-graph')
    prefix = project_relative(project) + '/'
    if (not isinstance(receipt_path, str) or not receipt_path.startswith(prefix + 'knowledge/product-evidence/')
            or not receipt_path.endswith('.json') or not graph.KNOWLEDGE.fullmatch(receipt_path[len(prefix):])):
        raise ValueError('Use an exact saved authority evidence file')
    revision = cli.commit_sha(repo, revision)
    record = graph.parse(cli.blob(repo, revision, receipt_path))
    if (not isinstance(record, dict) or set(record) != {'version', 'binding', 'supportingBindings', 'ownerBaseline',
                                                        'technicalInputs', 'decision', 'evidenceSha256'}
            or record['version'] != 1 or not isinstance(record['technicalInputs'], dict)
            or not record['technicalInputs']):
        raise ValueError('Invalid historical authority evidence')
    raw = json.dumps({k: v for k, v in record.items() if k != 'evidenceSha256'},
                     sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')
    if sha256(raw).hexdigest() != record['evidenceSha256']:
        raise ValueError('Historical authority evidence changed')
    binding = record['binding']
    source, consumer = binding['source'], binding['consumer']
    if consumer['project'] != project:
        raise ValueError('Historical task belongs to another project')
    assignment_source.verify(binding, sessions, thread=source['thread'], message=source['message'], quote=quote,
                             session=consumer['session'], project=project, product=consumer['product'],
                             checkout=consumer['checkout'], plan_sha256=consumer['planSha256'],
                             product_commit=consumer['productCommit'])
    supporting = record['supportingBindings']
    if not isinstance(supporting, list) or len(supporting) != len(supporting_quotes):
        raise ValueError('Supply every supporting source quote for historical replay')
    for extra, extra_quote in zip(supporting, supporting_quotes):
        extra_source = extra['source']
        assignment_source.verify(extra, sessions, thread=extra_source['thread'], message=extra_source['message'],
                                 quote=extra_quote, session=consumer['session'], project=project,
                                 product=consumer['product'], checkout=consumer['checkout'],
                                 plan_sha256=consumer['planSha256'], product_commit=consumer['productCommit'])
    decision = record['decision']
    if (not isinstance(decision, dict) or set(decision) != {'origin', 'textSha256', 'status', 'classification'}
            or decision['classification'] != 'coordinator-interpretation'
            or (decision['origin'], decision['status']) not in {('owner', 'accepted'), ('model', 'proposed')}
            or decision['origin'] == 'owner' and decision['textSha256'] not in
               {item['source']['quoteSha256'] for item in [binding, *supporting]}):
        raise ValueError('Invalid historical decision attribution')
    owner = record['ownerBaseline']
    pin = owner['commit']
    if not isinstance(pin, str) or not graph.COMMIT.fullmatch(pin) or cli.git(
            repo, 'merge-base', '--is-ancestor', pin, revision, check=False).returncode:
        raise ValueError('Historical owner baseline is outside saved history')
    requirements = product_plan.tools()[1]
    manifest = prefix + REQUIREMENTS
    with snapshot_members(repo, pin, project) as baseline, snapshot_members(repo, revision, project) as saved:
        old_manifest = cli.snapshot_input(repo, pin, manifest, baseline)
        old = requirements.load_entries(repo, project, old_manifest)
        old_names = {name for entry in old.values() for name in [entry['document'], *entry['sources']]}
        old_files = {name: cli.snapshot_input(repo, pin, name, baseline) for name in old_names}
        saved_manifest = cli.snapshot_input(repo, revision, manifest, saved)
        saved_entries = requirements.load_entries(repo, project, saved_manifest)
        saved_names = {name for entry in saved_entries.values() for name in [entry['document'], *entry['sources']]}
        saved_view = {'manifest': saved_manifest,
                      'files': {name: cli.snapshot_input(repo, revision, name, saved) for name in saved_names}}
        result = owner_baseline_preserve.verify(repo, project, old_manifest, old_files,
                                                {name: saved_view for name in ('commit', 'index', 'working')})
        pinned = owner['preservation']
        for key in ('ownerBaselineSha256', 'ownerEntries', 'ownerFiles'):
            if result[key] != pinned[key]:
                raise ValueError('The historical owner baseline differs from the evidence')
        if result['newInputsSha256ByView']['working'] != pinned['newInputsSha256ByView']['working']:
            raise ValueError('The historical new requirement inputs differ from the evidence')
        for name, expected in record['technicalInputs'].items():
            if (not isinstance(name, str) or not name.startswith(prefix + 'knowledge/')
                    or not isinstance(expected, str) or not graph.DIGEST.fullmatch(expected)
                    or sha256(cli.snapshot_input(repo, revision, name, saved)).hexdigest() != expected):
                raise ValueError('A historical technical input changed')
    plans = [name for name in record['technicalInputs'] if name.startswith(prefix + 'knowledge/product-plans/')]
    if len(plans) != 1 or record['technicalInputs'][plans[0]] != consumer['planSha256']:
        raise ValueError('Historical evidence must bind the exact saved plan')
    return {'status': 'integrity-checked', 'journalCommit': revision, 'evidenceSha256': record['evidenceSha256'],
            'ownerCommit': pin, 'admission': False}
