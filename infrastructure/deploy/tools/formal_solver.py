"""Isolated Z3 worker for a narrow implication and the decision-transition pilot."""
from __future__ import annotations

import ast
import json
import re
import sys
import time


MAX_SOURCE_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 512 * 1024
MAX_COMMANDS = 256
MAX_DEPTH = 64
MAX_TIMEOUT_MS = 5_000
RESOURCE_LIMIT = 100_000
RANKS = {"legacy": 0, "proposed": 1, "accepted": 2, "rejected": 3, "superseded": 3}
TERMINAL = {"rejected", "superseded"}
COMMANDS = {"declare-const", "declare-fun", "assert"}
TOKEN = re.compile(r'[ \t\r\n]+|;[^\r\n]*|\|[^|\\]*\||"(?:[^"]|"")*"|[()]|[^\x00-\x20;()|"\\]+')


def assertion_count(source: str) -> int:
    """Allowlist complete top-level commands before letting Z3 parse the text."""
    depth = position = assertions = commands = 0
    expecting_command = False
    for match in TOKEN.finditer(source):
        if match.start() != position:
            raise ValueError("unrecognized SMT-LIB token")
        position = match.end()
        token = match[0]
        if token[0] in " \t\r\n;":
            continue
        if expecting_command:
            if token not in COMMANDS:
                raise ValueError("allowed SMT-LIB commands: declare-const, declare-fun, assert")
            assertions += token == "assert"
            expecting_command = False
        elif token == "(":
            if not depth:
                commands += 1
                if commands > MAX_COMMANDS:
                    raise ValueError("too many SMT-LIB commands")
                expecting_command = True
            depth += 1
            if depth > MAX_DEPTH:
                raise ValueError("SMT-LIB nesting is too deep")
        elif token == ")" and depth:
            depth -= 1
        elif not depth:
            raise ValueError("expected a parenthesized SMT-LIB command")
    if position != len(source) or depth:
        raise ValueError("incomplete SMT-LIB input")
    if not assertions:
        raise ValueError("the final assertion must state the conclusion")
    return assertions


def decision_edges(source: str) -> list[tuple[str, str]]:
    """Read only the literal table declarations from Python source, without importing it."""
    module = ast.parse(source)
    declarations = {"STATUSES": [], "TRANSITIONS": []}
    for statement in module.body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            if isinstance(target, ast.Name) and target.id in declarations:
                declarations[target.id].append(statement.value)
    if any(len(values) != 1 for values in declarations.values()):
        raise ValueError("expected one literal STATUSES and one literal TRANSITIONS assignment")
    statuses = ast.literal_eval(declarations["STATUSES"][0])
    if (not isinstance(statuses, (tuple, list)) or len(statuses) != len(RANKS)
            or not all(isinstance(item, str) for item in statuses) or set(statuses) != RANKS.keys()):
        raise ValueError("the graph must declare the five documented decision statuses exactly once")
    table = declarations["TRANSITIONS"][0]
    if not isinstance(table, ast.Dict) or len(table.keys) != len(RANKS):
        raise ValueError("TRANSITIONS must be a literal with one entry per status")
    transitions = ast.literal_eval(table)
    if transitions.keys() != RANKS.keys():
        raise ValueError("TRANSITIONS keys must match the documented decision statuses")
    edges = []
    for start, ends in transitions.items():
        if not isinstance(ends, set) or not ends <= RANKS.keys():
            raise ValueError(f"destinations for {start} must be a set of documented statuses")
        edges.extend((start, end) for end in sorted(ends))
    return edges


def implication(z3, premises, conclusion, timeout_ms, describe_model):
    solver = z3.Solver()
    deadline = time.monotonic() + timeout_ms / 1000
    solver.set(rlimit=RESOURCE_LIMIT, timeout=timeout_ms)
    solver.add(*premises)
    result = solver.check()
    if result == z3.unsat:
        return "inconsistent", "premises are unsatisfiable"
    if result != z3.sat:
        return "unknown", "premise check: " + solver.reason_unknown()

    remaining_ms = int((deadline - time.monotonic()) * 1000)
    if remaining_ms <= 0:
        return "unknown", "solver time budget expired after checking premises"
    solver.set(timeout=remaining_ms)
    solver.add(z3.Not(conclusion))
    result = solver.check()
    if result == z3.unsat:
        return "proved", "premises are satisfiable; their conjunction with the negated conclusion is unsatisfiable"
    if result == z3.sat:
        return "counterexample", describe_model(solver.model())
    return "unknown", "negated conclusion check: " + solver.reason_unknown()


def check_smt(z3, source: str, timeout_ms: int):
    count = assertion_count(source)
    formulas = list(z3.parse_smt2_string(source))
    if len(formulas) != count:
        raise ValueError("parsed assertions do not match the input commands")
    return implication(z3, formulas[:-1], formulas[-1], timeout_ms, str)


def check_decisions(z3, source: str, timeout_ms: int):
    edges = decision_edges(source)
    statuses = list(RANKS)
    identifiers = {status: index for index, status in enumerate(statuses)}
    before, after = z3.Ints("status_before status_after")

    def edge(start, end):
        return z3.And(before == identifiers[start], after == identifiers[end])

    def describe_model(model):
        start = statuses[model.eval(before).as_long()]
        end = statuses[model.eval(after).as_long()]
        reason = "terminal status has an outgoing edge" if start in TERMINAL else "rank does not increase"
        return f"{start} -> {end}: {reason} ({RANKS[start]} -> {RANKS[end]})"

    declared = z3.Or([edge(start, end) for start, end in edges])
    legal = z3.Or([edge(start, end) for start in statuses for end in statuses
                   if start not in TERMINAL and RANKS[start] < RANKS[end]])
    status, detail = implication(z3, [declared], legal, timeout_ms, describe_model)
    if status == "proved":
        detail = f"all {len(edges)} literal edges increase rank; rejected and superseded are terminal"
    return status, detail


def solve_request(z3, request):
    allowed = ({"source", "timeoutMs"}, {"decisionSource", "timeoutMs"})
    if not isinstance(request, dict) or request.keys() not in allowed:
        raise ValueError("expected exactly source or decisionSource, and timeoutMs")
    timeout_ms = request["timeoutMs"]
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= MAX_TIMEOUT_MS:
        raise ValueError(f"timeoutMs must be an integer from 1 to {MAX_TIMEOUT_MS}")
    is_decision = "decisionSource" in request
    source = request["decisionSource" if is_decision else "source"]
    if not isinstance(source, str) or len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError(f"source must be text of at most {MAX_SOURCE_BYTES} UTF-8 bytes")
    if any(ord(char) < 32 and char not in "\t\r\n" for char in source):
        raise ValueError("source contains an unsupported control character")
    check = check_decisions if is_decision else check_smt
    return check(z3, source, timeout_ms)


def main() -> int:
    try:
        import z3
    except (ImportError, OSError):
        return 3

    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ValueError("request exceeds the JSON input size limit")
        status, detail = solve_request(z3, json.loads(raw))
    except (SyntaxError, ValueError, RecursionError, z3.Z3Exception) as err:
        status, detail = "invalid", str(err)
    detail = " ".join(detail.split())
    if len(detail) > 400:
        detail = detail[:397] + "..."
    print(json.dumps({"status": status, "detail": detail, "solverVersion": z3.get_version_string()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
