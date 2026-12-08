"""Bind portable AGPK agent roles to this workstation and retain reviewed runs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from local_execution import require_local_execution


ROLES = ("researcher", "developer", "critic")
HEX64 = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,100}")
RECIPE_FILE = Path(__file__).resolve().parent.parent / "profiles" / "local-agents-pilot.json"


def read_object(path):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f"Duplicate JSON field: {key}")
            value[key] = item
        return value

    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_file(path, expected):
    path = Path(path)
    if not path.is_absolute() or not isinstance(expected, str) or not HEX64.fullmatch(expected):
        raise ValueError("Expected an absolute file path and SHA-256")
    path = path.resolve(strict=True)
    if sha256(path) != expected:
        raise ValueError(f"File digest mismatch: {path}")
    return path


def bindings(recipe_path, host_path):
    from agent_runtime import parse_binding

    recipe = read_object(recipe_path)
    host = read_object(host_path)
    if recipe.get("version") != 1 or host.get("version") != 1:
        raise ValueError("Unsupported recipe or machine-binding version")
    if set(recipe["roles"]) != set(ROLES) or set(host["bindings"]) != set(ROLES):
        raise ValueError("Configure exactly the researcher, developer and critic roles")
    profiles = {}
    for role in ROLES:
        configured = recipe["roles"][role]
        binding_path = Path(host["bindings"][role])
        if not binding_path.is_absolute():
            raise ValueError("Machine binding must use absolute paths")
        facts = read_object(binding_path)
        for key in ("id", "artifactRepository", "revision", "quantization"):
            if facts["model"][key] != configured["model"][key]:
                raise ValueError(f"{role}: model {key} differs from the portable recipe")
        local_weights = [(Path(weight["path"]).name, weight["sha256"]) for weight in facts["model"]["weights"]]
        recipe_weights = [(weight["file"].rsplit("/", 1)[-1], weight["sha256"])
                          for weight in configured["model"]["weights"]]
        if local_weights != recipe_weights:
            raise ValueError(f"{role}: installed weight set differs from the portable recipe")
        binding = parse_binding(facts)
        if configured["effort"] not in facts["efforts"]:
            raise ValueError(f"{role}: the requested effort has no machine mapping")
        profiles[role] = {"binding": binding, "effort": configured["effort"],
                          "model": configured["model"], "maxTokens": configured["maxTokens"],
                          "timeoutSeconds": configured["timeoutSeconds"]}
    if profiles["developer"]["model"]["id"] == profiles["critic"]["model"]["id"]:
        raise ValueError("Developer and critic require different model IDs for independent local review")
    return recipe, host, profiles


def run(args):
    import dependency_graph as graph
    from agent_lean import verify
    from agent_runtime import infer
    from agent_workflow import run_task

    recipe, host, profiles = bindings(args.recipe, args.host)
    lean = checked_file(host["lean"]["path"], host["lean"]["sha256"])

    def complete(profile, system, prompt, schema):
        reply = infer(profile["binding"], system=system, prompt=prompt, schema=schema,
                      effort=profile["effort"], max_tokens=profile["maxTokens"],
                      timeout=profile["timeoutSeconds"])
        try:
            output = graph.parse(reply["output"])
        except ValueError as exc:
            exc.provenance = reply["provenance"]
            raise
        return output, reply["provenance"]

    result = run_task(args.task, args.checkout, args.runs, profiles, complete,
                      lambda term, policy, directory: verify(lean, policy, term, directory))
    receipt = Path(result["receiptPath"])
    (receipt.parent / "execution.json").write_text(json.dumps({
        "version": 1,
        "recipe": recipe,
        "receiptSha256": sha256(receipt),
        "toolSha256": {name: sha256(Path(__file__).with_name(name)) for name in (
            "local-agents.py", "agent_runtime.py", "agent_workflow.py", "agent_lean.py")},
    }, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return result


def git(checkout, *args):
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(checkout), "-c",
                                    "core.fsmonitor=false", *args], text=True,
                                   encoding="utf-8", timeout=20).strip()


def plan_install(args):
    from agent_runtime import machine_resources

    recipe = read_object(args.recipe)
    root = args.directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Installation destination must be a directory")
    planned = []
    for role in ROLES:
        profile = recipe["roles"][role]
        model = profile["model"]
        for weight in model["weights"]:
            planned.append({"role": role, **weight,
                            "url": f"https://huggingface.co/{model['artifactRepository']}/resolve/"
                                   f"{model['revision']}/{weight['file']}"})
    required = sum(weight["bytes"] for weight in planned) + 5 * 1024**3
    free = shutil.disk_usage(root).free
    return {"status": "resources-to-qualify" if free >= required else "insufficient-disk",
            "resources": machine_resources(), "availableBytes": free, "requiredBytes": required,
            "runtime": recipe["runtime"], "lean": recipe["lean"], "weights": planned}


def capture(args):
    project = args.project
    if not IDENTIFIER.fullmatch(project):
        raise ValueError("Invalid project ID")
    receipt = args.receipt.resolve(strict=True)
    if receipt.name != "receipt.json":
        raise ValueError("Select the terminal receipt.json")
    run_data = read_object(receipt)
    execution = read_object(receipt.with_name("execution.json"))
    if execution["receiptSha256"] != sha256(receipt):
        raise ValueError("Execution does not bind the selected receipt")
    run_id = run_data["id"]
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Invalid run ID")
    if run_data["status"] not in {"pending-review", "revision-requested", "blocked", "stale", "interrupted"}:
        raise ValueError("Run has not reached a terminal state")
    for name, digest in run_data["artifacts"].items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+\.json", name):
            raise ValueError("Invalid artifact name in run receipt")
        artifact = receipt.with_name(name)
        if artifact.resolve(strict=True).parent != receipt.parent or sha256(artifact) != digest:
            raise ValueError(f"Run artifact does not match its receipt: {name}")
    checkout = args.journal_checkout.resolve(strict=True)
    if (Path(git(checkout, "rev-parse", "--show-toplevel")).resolve() != checkout
            or git(checkout, "branch", "--show-current") != f"projects/{project}"):
        raise ValueError("Select the root of the matching journal branch")
    relative = f"projects/{project}"
    journal_sha = git(checkout, "rev-parse", "HEAD")
    pin = json.loads(git(checkout, "show", f"{journal_sha}:{relative}/index/dolt-head.json"))
    if run_data.get("declaredJournal") != {"gitCommit": journal_sha, "doltRevision": pin["commit"]}:
        raise ValueError("The task's declared Git/Dolt journal pair differs from this journal")
    destination = checkout / relative / "knowledge" / "local-agent-runs" / f"{run_id}.json"
    if destination.parent.resolve() != destination.parent:
        raise ValueError("Journal run records must use regular project directories")
    destination.parent.mkdir(parents=True, exist_ok=True)
    record = {"version": 1, "disposition": "recorded-for-review",
              "receipt": run_data, "execution": execution}
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(record, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
    return {"status": "recorded-for-review", "path": str(destination), "sha256": sha256(destination)}


def add_commands(parser):
    commands = parser.add_subparsers(dest="command", required=True)
    describe = commands.add_parser("recipe", help="Print a portable model recipe")
    prepare = commands.add_parser("plan-install", help="Inspect local resources and list pinned downloads")
    prepare.add_argument("--directory", type=Path, required=True)
    inspect = commands.add_parser("doctor", help="Validate bindings and probe this machine")
    execute = commands.add_parser("run", help="Run research, Lean, development and local critique")
    execute.add_argument("--task", type=Path, required=True)
    execute.add_argument("--checkout", type=Path, required=True)
    execute.add_argument("--runs", type=Path, required=True)
    for command in (describe, prepare, inspect, execute):
        command.add_argument("--recipe", type=Path, default=RECIPE_FILE)
    for command in (inspect, execute):
        command.add_argument("--host", type=Path, required=True)
    record = commands.add_parser("capture", help="Write a reviewed run receipt into its journal")
    record.add_argument("--receipt", type=Path, required=True)
    record.add_argument("--journal-checkout", type=Path, required=True)
    record.add_argument("--project", required=True)
    return commands


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_commands(parser)
    args = parser.parse_args(argv)
    try:
        require_local_execution()
        if args.command == "recipe":
            result = read_object(args.recipe)
        elif args.command == "plan-install":
            result = plan_install(args)
        elif args.command == "capture":
            result = capture(args)
        elif args.command == "doctor":
            from agent_runtime import doctor

            _, host, profiles = bindings(args.recipe, args.host)
            lean = checked_file(host["lean"]["path"], host["lean"]["sha256"])
            lean_version = subprocess.check_output([str(lean), "--version"], text=True, timeout=20)
            result = {"lean": lean_version.strip(), "roles": {
                role: doctor(profile["binding"]) for role, profile in profiles.items()
            }}
        else:
            result = run(args)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 1 if result.get("status") == "insufficient-disk" or (
            args.command == "run" and result["status"] != "pending-review") else 0
    except (KeyError, TypeError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
