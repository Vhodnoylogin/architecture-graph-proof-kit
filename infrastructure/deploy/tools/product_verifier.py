"""Check prior independent qualification. This module cannot activate a package."""


def qualified_successor(repo, pid, plan, receipt, record, certificate):
    """Verify an external operator's frozen pair of isolated replay reports.

    Only the protected installation selects the certificate and epoch. An
    untrusted caller can present bytes, never a verifier or trust callback.
    No certificate is created and no selected version is changed here.
    """
    import os
    from pathlib import Path

    import dependency_graph as graph
    import package_runtime
    from layout import project_path
    from product_development import check_execution_receipts, evidence_file, read_record
    from product_plan import SHA256, sha
    import trusted_checker_errors as counter

    def digest(value):
        return type(value) is str and SHA256.fullmatch(value) is not None

    def selection():
        if os.name != 'nt':
            raise ValueError('No protected Windows verifier selection')
        import winreg
        key = sha([pid, plan['product']])
        path = '\\'.join(['SOFTWARE', 'AGPK', 'Consent', key])
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
            installation, a = winreg.QueryValueEx(handle, 'Installation')
            journal, b = winreg.QueryValueEx(handle, 'Journal')
            approved, c = winreg.QueryValueEx(handle, 'VerifierCertificateSHA256')
            epoch, d = winreg.QueryValueEx(handle, 'VerifierEpoch')
        if ((a, b, c, d) != (winreg.REG_SZ, winreg.REG_SZ, winreg.REG_SZ, winreg.REG_QWORD)
                or not digest(installation) or not digest(approved) or type(epoch) is not int or epoch < 1
                or os.path.normcase(journal) != os.path.normcase(str(repo.resolve(strict=True)))):
            raise ValueError('Invalid external verifier selection')
        return installation, approved, epoch

    if (type(certificate) is not bytes or len(certificate) > 65536
            or any(type(item) is not dict or item.get('version') != 4 for item in (plan, record))
            or type(receipt) is not dict):
        raise ValueError('Expected bounded certificate and W4 inputs')
    installation, approved, epoch = selection()
    if graph.digest(certificate) != approved:
        raise ValueError('The independent operator did not select these certificate bytes')
    cert = graph.parse(certificate)
    stages = {'plan', 'stage', 'commit', 'registration', 'recovery'}
    fields = {'predecessor', 'target', 'dispatcher', 'review', 'test', 'acceptance',
              'plan', 'receipt', 'record', 'oldClosure', 'newClosure', 'installation', 'observer'}
    if (type(cert) is not dict or cert.keys() != fields | {'epoch', 'reports'}
            or not all(digest(cert[k]) for k in fields) or cert['installation'] != installation
            or type(cert['epoch']) is not int or cert['epoch'] != epoch
            or type(cert['reports']) is not list or len(cert['reports']) != 2):
        raise ValueError('Invalid successor certificate scope')
    journal = project_path(repo, pid)

    def verify_evidence():
        package_runtime.verify_projection(repo, pid, core_only=True)
        pin = package_runtime.read_pin(repo)
        if not pin or pin['sha256'] != cert['predecessor']:
            raise ValueError('Expected the active predecessor package')
        tools = repo / 'infrastructure/deploy/tools'
        # The external observer may be qualified before the old package
        # contains this reader. Never select it from the candidate's tree.
        observer = Path(__file__).resolve(strict=True)
        helper = Path(counter.__file__).resolve(strict=True)
        if (helper != observer.with_name('trusted_checker_errors.py')
                or sha({p.name: graph.digest(p.read_bytes()) for p in (observer, helper)}) != cert['observer']):
            raise ValueError('The independent comparison module changed')
        if graph.digest((tools / 'private_verifier_dispatch.py').read_bytes()) != cert['dispatcher']:
            raise ValueError('Verifier dispatcher changed')
        if (not graph.ID.fullmatch(record['id']) or record['id'] != plan['id']
                or read_record(repo, pid, journal / 'knowledge/product-changes' / (record['id'] + '.json')) != record):
            raise ValueError('Review the exact registered development record')
        load = lambda name: evidence_file(journal, name).read_bytes()
        if (graph.parse(load(record['plan']['path'])) != plan
                or graph.parse(load(record['plan']['receipt'])) != receipt
                or record['plan']['sha256'] != receipt['planSha256']):
            raise ValueError('Plan, receipt and change record disagree')
        check_execution_receipts(record, load, local=repo.parent / 'local', project=pid)
        if selection() != (installation, approved, epoch):
            raise ValueError('Protected selection moved')

    if (record.get('productAcceptance', {}).get('status') != 'passed'
            or not record.get('checks') or any(c.get('outcome') != 'passed' for c in record['checks'])):
        raise ValueError('Complete all tests, review and acceptance before comparison')
    verify_evidence()
    checks = [c for c in record['checks'] if c['method'] == 'test']
    tests = {test['id'] for test in plan['tests']}
    subject = sha([installation, pid, epoch, cert['predecessor'], cert['target'],
                   sha(plan), sha(receipt), sha(record)])
    outputs = []
    for report, package, closure in zip(cert['reports'], ('predecessor', 'target'), ('oldClosure', 'newClosure')):
        if (type(report) is not dict or report.keys() != {'subject', 'package', 'dispatcher', 'closure', 'results'}
                or report['subject'] != subject or report['package'] != cert[package]
                or report['closure'] != cert[closure] or report['dispatcher'] != cert['dispatcher']
                or type(report['results']) is not dict or report['results'].keys() != stages
                or not all(type(v) is dict and v.keys() == {'status', 'digest'}
                           and v['status'] == 'passed' and digest(v['digest'])
                           for v in report['results'].values())):
            raise ValueError('Wrong replay subject, inventory or stage set')
        outputs.append(report['results'])
    errors = counter.trusted_checker_errors(
        int(len({cert['predecessor'], cert['target'], cert['review'], cert['dispatcher'], cert['observer'], approved}) != 6),
        int(cert['oldClosure'] == cert['newClosure']),
        int(not checks or sha(checks) != cert['test'] or sha(record['productAcceptance']) != cert['acceptance']),
        int(not tests or tests != set(receipt['testProofs']) or not receipt['checks']
            or receipt['architecture']['admission'] != 'proved'
            or any(p['status'] != 'proved-model' for p in receipt['testProofs'].values())),
        int(any(sha(obj) != cert[key] for key, obj in [('plan', plan), ('receipt', receipt), ('record', record)])
            or record['agentReview']['sha256'] != cert['review'] or record['commit'] == receipt['productCommit']
            or any(plan[k] != receipt[k] or plan[k] != record[k] for k in ('product', 'id'))),
        int(outputs[0] != outputs[1]))
    if errors:
        raise ValueError('Invalid successor evidence')
    verify_evidence()
    return approved
