"""Check that a candidate SMT property covers an independently approved property."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time

# Isolated Python does not put the script directory on sys.path.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
else:
    import formal_runtime
    from optional_runtime import run_worker

import formal_solver


FIELDS = ("assumptions", "approved", "candidate", "witness")
QUERY_MS = 1500
TOTAL_SECONDS = 6
PROCESS_ATTEMPTS = 2
WORKER_STATUSES = {
    "covers", "weaker", "inconsistent_domain", "unreachable_witness", "insensitive", "unknown", "invalid",
}


def _single_term(source):
    """Reject command injection before placing a term inside an assert form."""
    position = depth = terms = 0
    for match in formal_solver.TOKEN.finditer(source):
        if match.start() != position:
            raise ValueError("Unrecognized SMT-LIB token")
        position = match.end()
        token = match[0]
        if token[0] in " \t\r\n;":
            continue
        if token == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("Unexpected closing parenthesis in SMT term")
        else:
            if depth == 0:
                terms += 1
            if token == "(":
                depth += 1
    if position != len(source) or depth or terms != 1:
        raise ValueError("Expected exactly one SMT term")


def _assertions(inputs):
    if (not isinstance(inputs, dict) or inputs.keys() != set(FIELDS)
            or any(not isinstance(value, str) for value in inputs.values())):
        raise ValueError("Expected an SMT prelude and three Boolean terms")
    if sum(len(value) for value in inputs.values()) > formal_solver.MAX_SOURCE_BYTES:
        raise ValueError("SMT comparison exceeds the source size limit")
    source = "\n".join([inputs["assumptions"], *(f"(assert\n{inputs[key]}\n)" for key in FIELDS[1:])])
    if len(source.encode("utf-8")) > formal_solver.MAX_SOURCE_BYTES:
        raise ValueError("SMT comparison exceeds the source size limit")
    for value in inputs.values():
        if any(ord(char) < 32 and char not in "\t\r\n" for char in value):
            raise ValueError("Unsupported SMT-LIB control character")
    for key in FIELDS[1:]:
        _single_term(inputs[key])
    domain_count = formal_solver.assertion_count(inputs["assumptions"] + "\n(assert true)") - 1
    count = formal_solver.assertion_count(source)
    if count != domain_count + 3:
        raise ValueError("Expected three assertions after the SMT prelude")
    return source, count


def _solve(z3, inputs):
    source, count = _assertions(inputs)
    formulas = list(z3.parse_smt2_string(source))
    if len(formulas) != count:
        raise ValueError("Parsed SMT assertions do not match the requested forms")
    approved, candidate, witness = formulas[-3:]
    solver = z3.Solver()
    solver.add(*formulas[:-3])
    deadline = time.monotonic() + TOTAL_SECONDS
    checks = {}
    queries = (
        ("domain", (), "sat", "inconsistent_domain"),
        ("witness", (witness, approved, candidate), "sat", "unreachable_witness"),
        ("sensitivity", (z3.Not(approved),), "sat", "insensitive"),
        ("weakness", (candidate, z3.Not(approved)), "unsat", "weaker"),
    )
    for name, conditions, expected, different in queries:
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            checks[name] = {"status": "unknown", "detail": "Comparison reached its time budget"}
            return "unknown", checks
        solver.push()
        solver.set(timeout=min(QUERY_MS, remaining), rlimit=formal_solver.RESOURCE_LIMIT)
        solver.add(*conditions)
        result = solver.check()
        outcome = {"status": str(result)}
        if result == z3.unknown:
            outcome["detail"] = solver.reason_unknown()[:400]
        elif name == "weakness" and result == z3.sat:
            outcome["counterexample"] = str(solver.model())[:400]
        solver.pop()
        checks[name] = outcome
        if result == z3.unknown:
            return "unknown", checks
        if outcome["status"] != expected:
            return different, checks
    return "covers", checks


def compare(repo, assumptions, approved, candidate, witness, *, mode="auto") -> dict:
    """Check candidate ⇒ approved in a common domain and report the exact SMT input digests.

    The reviewed approved term and domain must come from outside the candidate proof.
    The witness should describe a required reachable case in which both goals can hold.
    """
    inputs = dict(zip(FIELDS, (assumptions, approved, candidate, witness)))
    report = {"version": 1, "scope": "abstract-goal-implication", "mode": mode, "checks": {}}
    try:
        _assertions(inputs)
        report["inputs"] = {key: sha256(text.encode("utf-8")).hexdigest() for key, text in inputs.items()}
        if mode == "off":
            return {**report, "status": "disabled"}
        if mode != "auto":
            raise ValueError("Formal verification mode must be auto or off")
        runtime = formal_runtime.solver(Path(repo).resolve())
        if runtime is None:
            return {**report, "status": "unavailable", "detail": "Install the pinned Z3 runtime"}
        worker = Path(__file__).resolve()
        report["runtime"] = runtime.platform
        files = {path.name: path.read_bytes() for path in (
            worker, worker.with_name("formal_solver.py"), worker.with_name("formal_runtime.py"),
            worker.with_name("optional_runtime.py"), formal_runtime.REQUIREMENTS,
        )}
        report["tools"] = {name: sha256(data).hexdigest() for name, data in files.items()}
        # A slow local runtime startup can exhaust the outer wall clock without
        # the solver answering. Retry that transport timeout once with the
        # same runtime, inputs, solver budget, and version checks.
        for attempt in range(PROCESS_ATTEMPTS):
            try:
                result = run_worker(files[worker.name], json.dumps(inputs).encode("ascii"), runtime=runtime,
                                    timeout=TOTAL_SECONDS + 1, name=worker.name,
                                    dependencies={"formal_solver.py": files["formal_solver.py"]})
                break
            except subprocess.TimeoutExpired as error:
                report.setdefault('timeouts', []).append(dict(attempt=attempt+1, error=str(error)[:600]))
                if attempt + 1 == PROCESS_ATTEMPTS:
                    raise
        if result.returncode == 3:
            return {**report, "status": "unavailable", "detail": "Pinned Z3 could not be loaded"}
        if result.returncode:
            return {**report, "status": "invalid", "detail": "SMT comparison worker failed"}
        outcome = json.loads(result.stdout)
        if (not isinstance(outcome, dict) or outcome.keys() - {"solverVersion", "status", "checks", "detail"}
                or not isinstance(outcome.get("status"), str) or outcome["status"] not in WORKER_STATUSES):
            raise ValueError("Unexpected SMT comparison worker response")
        expected_version = formal_runtime.package_version().rsplit(".", 1)[0]
        if outcome.get("solverVersion") != expected_version:
            return {**report, "status": "unavailable", "detail": "Installed solver differs from the pin"}
        return {**report, **outcome}
    except subprocess.TimeoutExpired:
        return {**report, "status": "unknown", "detail": "Comparison process reached its wall-clock limit"}
    except OSError as error:
        return {**report, "status": "unavailable", "detail": str(error)}
    except (ValueError, RecursionError) as error:
        return {**report, "status": "invalid", "detail": str(error)}


def _worker():
    try:
        import z3
    except (ImportError, OSError):
        return 3
    result = {"solverVersion": z3.get_version_string()}
    try:
        raw = sys.stdin.buffer.read(formal_solver.MAX_REQUEST_BYTES + 1)
        if len(raw) > formal_solver.MAX_REQUEST_BYTES:
            raise ValueError("SMT comparison request exceeds its byte limit")
        status, checks = _solve(z3, json.loads(raw))
        result.update(status=status, checks=checks)
    except (ValueError, RecursionError, z3.Z3Exception) as error:
        result.update(status="invalid", detail=str(error)[:400])
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(_worker())
