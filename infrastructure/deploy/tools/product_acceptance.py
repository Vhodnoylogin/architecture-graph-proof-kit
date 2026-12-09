"""Validate post-code test and product acceptance evidence for a version 3 record."""
import dependency_graph as graph


RUN_STATUSES = {'passed', 'failed'}
UNRUN_STATUSES = {'pending', 'not-applicable', 'blocked'}
DISPOSITION = {'status', 'reason'}
BLOCKED = DISPOSITION | {'authority', 'evidence'}
PERFORMED = DISPOSITION | {'commit', 'scenario', 'criteria', 'artifactSha256',
                           'environment', 'authority', 'evidence'}
EXECUTION = {'commit', 'command', 'exitCode', 'receipt'}
RECEIPT = {'version', 'commit', 'command', 'exitCode', 'stdoutSha256', 'stderrSha256'}
MANAGED_RECEIPT = RECEIPT | {'project', 'product', 'run', 'stage', 'afterTests'}


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and '\0' not in value


def _digest(value):
    return isinstance(value, str) and bool(graph.DIGEST.fullmatch(value))


def _path(value):
    return isinstance(value, str) and bool(graph.KNOWLEDGE.fullmatch(value))


def _evidence_map(value):
    return isinstance(value, dict) and bool(value) and all(
        _path(path) and _digest(digest) for path, digest in value.items())


def _criteria(value):
    return isinstance(value, list) and bool(value) and all(_text(item) for item in value)


def validate_plan(value):
    """Require the product scenario and criteria, or a reason that they do not apply."""
    if not isinstance(value, dict):
        raise ValueError('Declare whether product acceptance is required in the plan')
    if (value.get('status') == 'required' and value.keys() == {'status', 'scenario', 'criteria'}
            and _text(value['scenario']) and _criteria(value['criteria'])):
        return
    if (value.get('status') == 'not-applicable' and value.keys() == DISPOSITION
            and _text(value['reason'])):
        return
    raise ValueError('Plan a product acceptance scenario and criteria or explain why it does not apply')


def check_plan(plan, record):
    """Keep the design-stage acceptance decision and scenario attached to the result."""
    planned = plan.get('productAcceptance')
    validate_plan(planned)
    result = record['productAcceptance']
    status = result['status']
    if planned['status'] == 'not-applicable':
        if result != planned:
            raise ValueError('Product acceptance must preserve the planned not-applicable disposition and reason')
        return
    if status not in RUN_STATUSES | {'pending', 'blocked'}:
        raise ValueError('A required product acceptance check cannot become not-applicable')
    if status in RUN_STATUSES and any(result[field] != planned[field] for field in ('scenario', 'criteria')):
        raise ValueError('Product acceptance results must match the planned scenario and criteria')


def _validate_execution(check, commit):
    execution = check.get('execution')
    if (not isinstance(execution, dict) or execution.keys() != EXECUTION or execution['commit'] != commit
            or type(execution['exitCode']) is not int):
        raise ValueError('A v3 implementation test must record execution against the exact product commit')
    command = execution['command']
    if (not isinstance(command, list) or not command or not _text(command[0])
            or not all(isinstance(arg, str) and '\0' not in arg for arg in command)):
        raise ValueError('An implementation test needs the exact nonempty command argv')
    expected_outcome = 'passed' if execution['exitCode'] == 0 else 'failed'
    if check.get('outcome') != expected_outcome:
        raise ValueError('The implementation test outcome differs from its exit code')
    receipt = execution['receipt']
    if (not _path(receipt) or receipt not in check.get('evidence', [])
            or not _digest(check.get('evidenceSha256', {}).get(receipt))):
        raise ValueError('A v3 implementation test must include its hashed runner receipt in evidence')


def validate_test_receipt(check, receipt, record=None):
    """Match the external runner receipt to the execution already validated in the record."""
    execution = check['execution']
    if (not isinstance(receipt, dict) or type(receipt.get('version')) is not int
            or receipt.keys() != {1: RECEIPT, 2: MANAGED_RECEIPT,
                                  3: MANAGED_RECEIPT | {'verifiedTest'}}.get(receipt['version'])
            or type(receipt['exitCode']) is not int
            or any(receipt[field] != execution[field] for field in ('commit', 'command', 'exitCode'))
            or not all(_digest(receipt[field]) for field in ('stdoutSha256', 'stderrSha256'))):
        raise ValueError('The implementation test runner receipt differs from the recorded execution')
    if receipt['version'] >= 2 and (receipt['stage'] != 'test' or receipt['afterTests'] != {}
                                    or (record is not None and receipt['product'] != record['product'])):
        raise ValueError('The managed execution is not an implementation test for this product')


def validate_acceptance_receipt(record, receipt):
    acceptance = record['productAcceptance']
    required_tests = {check['execution']['receipt']: check['evidenceSha256'][check['execution']['receipt']]
                      for check in record['checks'] if check['method'] == 'test' and check['outcome'] == 'passed'}
    if (not isinstance(receipt, dict) or receipt.keys() != MANAGED_RECEIPT or receipt['version'] != 2
            or receipt['stage'] != 'acceptance' or receipt['product'] != record['product']
            or receipt['commit'] != record['commit'] or type(receipt['exitCode']) is not int
            or (receipt['exitCode'] == 0) != (acceptance['status'] == 'passed')
            or receipt['afterTests'] != required_tests
            or not all(_digest(receipt[field]) for field in ('stdoutSha256', 'stderrSha256'))):
        raise ValueError('Product acceptance needs a matching execution receipt after the passing tests')


def validate(record, *, delivery=False):
    """Check an explicit product acceptance disposition independently of automated tests."""
    commit = record['commit']
    checks = record['checks']
    if not isinstance(commit, str) or not graph.COMMIT.fullmatch(commit):
        raise ValueError('V3 checks must reference the full product commit')
    tested = False
    for check in checks:
        if check['method'] == 'test':
            _validate_execution(check, commit)
            tested = tested or check['outcome'] == 'passed'
        elif 'execution' in check:
            raise ValueError('Only an implementation test may record a test runner execution')
    if not tested:
        raise ValueError('A v3 change requires a passing implementation test on its exact product commit')
    if delivery and any(check['method'] == 'test' and check['outcome'] == 'failed' for check in checks):
        raise ValueError('Resolve failed implementation tests before finalizing or delivering the change')

    acceptance = record.get('productAcceptance')
    if (not isinstance(acceptance, dict) or not isinstance(acceptance.get('status'), str)
            or acceptance['status'] not in RUN_STATUSES | UNRUN_STATUSES or not _text(acceptance.get('reason'))):
        raise ValueError('Record the product acceptance status and its reason')
    status = acceptance['status']
    if status == 'blocked':
        if (acceptance.keys() != BLOCKED or not _text(acceptance['authority'])
                or not _evidence_map(acceptance['evidence'])):
            raise ValueError('Blocked product acceptance requires the specific authority and hashed restriction evidence')
    elif status in UNRUN_STATUSES:
        if acceptance.keys() != DISPOSITION:
            raise ValueError('Unrun product acceptance may record only its status and reason')
    else:
        if (acceptance.keys() not in (PERFORMED, PERFORMED | {'executionReceipt'}) or acceptance['commit'] != commit
                or not _text(acceptance['scenario']) or not _digest(acceptance['artifactSha256'])
                or not _text(acceptance['authority']) or not _evidence_map(acceptance['evidence'])):
            raise ValueError('Performed product acceptance requires the exact commit, scenario, artifact, authority and evidence')
        criteria, environment = acceptance['criteria'], acceptance['environment']
        if not _criteria(criteria):
            raise ValueError('Performed product acceptance requires its concrete acceptance criteria')
        if (not isinstance(environment, dict) or not environment
                or not all(_text(name) and _text(value) for name, value in environment.items())):
            raise ValueError('Performed product acceptance requires a pinned product environment')
        if 'executionReceipt' in acceptance and acceptance['executionReceipt'] not in acceptance['evidence']:
            raise ValueError('Include the acceptance execution receipt in the hashed acceptance evidence')
    if delivery and status in {'pending', 'failed'}:
        raise ValueError(f'Product acceptance is {status}; resolve it before finalizing or delivering the change')


def evidence(record):
    """Return journal paths and exact hashes from a validated product acceptance record."""
    return record.get('productAcceptance', {}).get('evidence', {})
