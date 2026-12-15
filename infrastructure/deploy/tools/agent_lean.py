"""Verify a bounded candidate proof against an orchestrator-approved Lean claim."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import textwrap
import time

from resource_manager import Resources, run as managed_run
from storage_io import filesystem_path


THEOREM = "agpkVerifiedProof"
IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9']*"
NAME = re.compile(rf"{IDENTIFIER}(?:\.{IDENTIFIER})*")
# Lean permits decimal subscripts on local binder names. Keep qualified
# constants and the policy vocabulary unchanged and preserve proof bytes.
LOCAL_NAME = IDENTIFIER + r"[₀-₉]*"
PROOF_TOKEN = re.compile(rf"[ \n\r\t]+|{NAME.pattern}[₀-₉]*|[0-9]+|=>|[(),⟨⟩]")
TARGET_CHARS = re.compile(r"[a-zA-Z0-9_.' \n\t(),:{}\[\]∀∃→↔∧∨¬=≠≤≥<>+\-*/^%∈∉∅]+")
RESERVED = frozenset("""
    admit axiom by by_elab calc class command do elab else end example false
    for fun have if import in include_str inductive let macro match mutual
    namespace nomatch notation opaque open partial prelude return run_tac
    section show sorry structure syntax then theorem true universe unsafe
    variable where with
""".split())
STANDARD_AXIOMS = {"Classical.choice", "propext", "Quot.sound"}
TACTICS = {"intro", "exact", "apply", "constructor", "assumption", "rfl"}
LOGICAL_ERROR = re.compile(
    r"^(?:(?:application )?type mismatch|unsolved goals|failed to unify|tactic [\x60'][A-Za-z_]+[\x60'] failed)\b",
    re.IGNORECASE,
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _target(policy: dict, key: str) -> str:
    value = policy.get(key)
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 4096
        or not TARGET_CHARS.fullmatch(value)
        or any(token in value for token in (":=", "--", "/-", "-/"))
        or RESERVED.intersection(NAME.findall(value))
    ):
        raise ValueError(f"{key} must be an approved core Lean proposition expression")
    brackets = []
    for char in value:
        if char in "([{":
            brackets.append(char)
        if char in ")]}" and (not brackets or brackets.pop() != {")": "(", "]": "[", "}": "{"}[char]):
            raise ValueError(f"unbalanced delimiters in {key}")
    if brackets:
        raise ValueError(f"unbalanced delimiters in {key}")
    return value


def _names(policy: dict, key: str) -> set[str]:
    values = policy.get(key, [])
    if (
        not isinstance(values, list)
        or len(values) > 64
        or any(not isinstance(value, str) or not NAME.fullmatch(value) for value in values)
        or len(values) != len(set(values))
    ):
        raise ValueError(f"{key} must list distinct Lean identifiers")
    return set(values)


def _binders(tokens: list[str]) -> set[str]:
    if not tokens or any(
        not re.fullmatch(LOCAL_NAME, token)
        or token in RESERVED
        or token in TACTICS
        for token in tokens
    ):
        raise ValueError("expected untyped proof variable names")
    return set(tokens)


def _tokens(proof: str) -> list[str]:
    tokens = []
    position = 0
    for match in PROOF_TOKEN.finditer(proof):
        if match.start() != position:
            raise ValueError("unsupported syntax in candidate proof")
        position = match.end()
        if not match[0].isspace():
            tokens.append(match[0])
    if position != len(proof) or not tokens or len(tokens) > 192:
        raise ValueError("candidate proof is empty, unsupported, or too complex")
    return tokens


def _check_term(tokens: list[str], names: set[str], locals_: set[str]) -> None:
    """Parse an application, lambda, parenthesized term or anonymous constructor."""
    position = 0

    def term(scope: set[str], depth: int) -> None:
        nonlocal position
        if depth > 24 or position >= len(tokens):
            raise ValueError("candidate proof term is incomplete or nested too deeply")
        if tokens[position] == "fun":
            position += 1
            start = position
            while position < len(tokens) and tokens[position] != "=>":
                position += 1
            if position >= len(tokens):
                raise ValueError("candidate lambda is missing =>")
            bound = _binders(tokens[start:position])
            position += 1
            term(scope | bound, depth + 1)
            return
        start = position
        while position < len(tokens) and (token := tokens[position]) not in {")", "⟩", ","}:
            position += 1
            if token == "(":
                term(scope, depth + 1)
                close(")")
            elif token == "⟨":
                term(scope, depth + 1)
                while position < len(tokens) and tokens[position] == ",":
                    position += 1
                    term(scope, depth + 1)
                close("⟩")
            elif token not in names and token not in scope and not token.isdecimal():
                raise ValueError(f"unapproved name or syntax in proof term: {token}")
        if position == start:
            raise ValueError("expected a proof term")

    def close(expected: str) -> None:
        nonlocal position
        if position >= len(tokens) or tokens[position] != expected:
            raise ValueError(f"expected {expected} in proof term")
        position += 1

    term(locals_, 0)
    if position != len(tokens):
        raise ValueError("unexpected trailing proof syntax")


def _check_proof(proof: str, names: set[str]) -> str:
    if not isinstance(proof, str) or len(proof) > 4096 or not proof.strip():
        raise ValueError("candidate proof must be a nonempty bounded string")
    proof = proof.strip()
    if not re.match(r"by(?:[ \n\r\t]|$)", proof):
        tokens = _tokens(proof)
        _check_term(tokens, names, set())
        return " ".join(tokens)
    lines = [line.strip(" \r\t") for line in proof[2:].split("\n") if line.strip(" \r\t")]
    if not lines or len(lines) > 24:
        raise ValueError("candidate by proof must contain between one and 24 tactic lines")
    rendered = ["by"]
    locals_: set[str] = set()
    for line in lines:
        bullet = line.startswith("·")
        tactic, *arguments = _tokens(line[1:] if bullet else line)
        if tactic not in TACTICS:
            raise ValueError(f"unsupported proof tactic: {tactic}")
        if tactic == "intro":
            locals_.update(_binders(arguments))
        elif tactic in {"exact", "apply"}:
            _check_term(arguments, names, locals_)
        elif arguments:
            raise ValueError(f"unexpected arguments to {tactic}")
        indentation = "  · " if bullet else "  "
        rendered.append(indentation + " ".join([tactic, *arguments]))
    return "\n".join(rendered)


def _invoke(
    lean_executable: Path, args: list[str], directory: Path, log_name: str, timeout: int
) -> tuple[str, dict]:
    started = time.monotonic()
    environment = {name: value for name, value in os.environ.items() if not name.upper().startswith("LEAN_")}
    environment["NO_COLOR"] = "1"
    exit_code = None
    source = directory / args[-1]
    source_present = args[-1].endswith(".lean")
    cwd = directory
    native_args = args
    if os.name == "nt":
        # CreateProcess limits its working directory even with extended-length
        # file APIs. Lean accepts the absolute source path as an argument.
        cwd = Path(lean_executable).anchor
        if source_present:
            native_args = [*args[:-1], str(filesystem_path(source))]
    status = "completed"
    ticket = None
    try:
        completed = managed_run(
            "lean", [str(lean_executable), *native_args], resources=Resources(ram_mib=512),
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
        output = completed.stdout
        exit_code = completed.returncode
        ticket = completed.resource_ticket
    except subprocess.TimeoutExpired as exc:
        output = exc.output or b""
        status = "timeout"
    except OSError as exc:
        output = str(exc).encode("utf-8")
        status = "unavailable"
    log_path = directory / log_name
    log_path.write_bytes(output)
    receipt = {
        "args": args,
        "exitCode": exit_code,
        "elapsedMs": round((time.monotonic() - started) * 1000),
        "status": status,
        "logPath": f"{directory.name}/{log_name}",
        "logSha256": _sha256(output),
    }
    if ticket:
        receipt["resourceTicket"] = ticket
    if source_present:
        receipt["sourcePath"] = f"{directory.name}/{source.name}"
        receipt["sourceSha256"] = _sha256(source.read_bytes())
    return output.decode("utf-8", errors="replace"), receipt


def _diagnostics(output: str, severity: str, *, excluded_kinds: tuple[str, ...] = ()) -> list[str]:
    found = []
    for line in output.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(item, dict)
            and item.get("severity") == severity
            and isinstance(item.get("data"), str)
            and item.get("kind") not in excluded_kinds
        ):
            found.append(item["data"].strip())
    return found


def _axioms(output: str) -> set[str] | None:
    messages = _diagnostics(output, "information")
    if messages == [f"'{THEOREM}' does not depend on any axioms"]:
        return set()
    if len(messages) != 1:
        return None
    match = re.fullmatch(rf"'{THEOREM}' depends on axioms: \[([^\[\]]+)\]", messages[0])
    if not match:
        return None
    return {item.strip() for item in match[1].split(",")}


def _source(target: str, proof: str | None) -> str:
    source = "set_option maxHeartbeats 100000\n"
    source += "def agpkTarget : Prop := (\n" + textwrap.indent(target, "  ") + "\n)\n"
    if proof is not None:
        source += (
            f"theorem {THEOREM} : agpkTarget := (\n{textwrap.indent(proof, '  ')}\n)\n"
            f"#print axioms {THEOREM}\n"
        )
    return source


def verify(lean_executable: Path, policy: dict, proof_term: str, run_dir: Path) -> dict:
    """Run the sealed positive claim, axiom audit and independent negative control."""
    result = {
        "method": "lean-kernel",
        "status": "blocked",
        "targetTypechecked": False,
        "negativeTargetTypechecked": False,
        "proofAccepted": False,
        "negativeControlRejected": False,
        "steps": {},
    }
    try:
        if not isinstance(policy, dict):
            raise ValueError("a Lean policy object is required")
        version = policy.get("version")
        if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", version):
            raise ValueError("an exact Lean version is required")
        timeout = policy.get("timeoutSeconds", 20)
        if type(timeout) is not int or not 1 <= timeout <= 120:
            raise ValueError("Lean timeoutSeconds must be an integer from 1 to 120")
        target = _target(policy, "target")
        negative = _target(policy, "negativeTarget")
        if target.strip() == negative.strip():
            raise ValueError("the negative target must differ from the target")
        allowed_axioms = _names(policy, "allowedAxioms")
        if allowed_axioms - STANDARD_AXIOMS:
            raise ValueError("only explicitly approved standard Lean axioms can be permitted")
        proof_names = _names(policy, "proofIdentifiers")
        if any(RESERVED.intersection(name.split(".")) or "sorryAx" in name for name in proof_names):
            raise ValueError("unsupported identifiers in the proof policy")
    except ValueError as exc:
        return {**result, "reason": str(exc)}
    result.update(
        policySha256=_sha256(json.dumps(policy, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()),
        targetSha256=_sha256(target.encode()),
        negativeTargetSha256=_sha256(negative.encode()),
    )
    try:
        proof = _check_proof(proof_term, proof_names)
    except ValueError as exc:
        return {**result, "status": "rejected", "reason": str(exc)}
    result["proofTermSha256"] = _sha256(proof_term.encode())
    try:
        executable = Path(lean_executable).resolve(strict=True)
        result["leanExecutableSha256"] = _sha256(executable.read_bytes())
        directory = filesystem_path(Path(run_dir)).resolve(strict=True) / "lean-check"
        directory.mkdir()
    except (OSError, TypeError) as exc:
        return {**result, "reason": str(exc)}

    def step(name: str, source: str | None = None) -> tuple[str, dict]:
        args = ["--version"]
        if source is not None:
            filename = f"{name}.lean"
            (directory / filename).write_bytes(source.encode())
            args = ["--json", filename]
        output, receipt = _invoke(executable, args, directory, f"{name}.log", timeout)
        result["steps"][name] = receipt
        return output, receipt

    output, receipt = step("version")
    result["leanVersionOutput"] = output.strip()
    detected = re.search(r"^Lean \(version ([^,\s)]+)", output)
    if receipt["exitCode"] != 0 or not detected or detected[1] != version:
        return {**result, "reason": "Lean did not report the required exact version"}
    result["leanVersion"] = detected[1]

    declarations = [("target", target, "targetTypechecked"), ("negative-target", negative, "negativeTargetTypechecked")]
    for name, expression, flag in declarations:
        _, receipt = step(name, _source(expression, None))
        if receipt["exitCode"] != 0:
            return {**result, "reason": f"{name} did not typecheck as a Lean proposition"}
        result[flag] = True

    output, receipt = step("proof", _source(target, proof))
    if receipt["status"] != "completed":
        return {**result, "reason": f"Lean proof check {receipt['status']}"}
    if receipt["exitCode"] != 0:
        return {**result, "status": "rejected", "reason": "Lean did not accept the candidate proof"}
    axioms = _axioms(output)
    if axioms is None:
        return {**result, "reason": "Lean did not provide an unambiguous axiom audit"}
    result["axioms"] = sorted(axioms)
    if axioms - allowed_axioms or _diagnostics(output, "warning", excluded_kinds=("linter.unusedVariables",)):
        return {**result, "status": "rejected", "reason": "Lean reported unapproved axioms or warnings"}
    result["proofAccepted"] = True

    output, receipt = step("negative-proof", _source(negative, proof))
    if receipt["exitCode"] == 0:
        return {**result, "status": "rejected", "reason": "Lean accepted the proof on the negative target"}
    errors = _diagnostics(output, "error")
    if receipt["exitCode"] != 1 or not errors or not all(LOGICAL_ERROR.search(error) for error in errors):
        return {**result, "reason": "Lean did not provide a logical rejection on the negative target"}
    result.update(status="verified", negativeControlRejected=True)
    return result
