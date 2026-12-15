"""Bind portable AGPK agent roles to this workstation and retain reviewed runs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from resource_manager import run as managed_run
import sys
from urllib.parse import urlsplit

from local_execution import require_local_execution
from storage_io import atomic_write, filesystem_path


ROLES = ("researcher", "developer", "critic")
HEX64 = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,100}")
RECIPE_FILE = Path(__file__).resolve().parent.parent / "profiles" / "local-agents-pilot.json"
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
FILE_PATH = re.compile(r"[A-Za-z0-9_+-][A-Za-z0-9_.+-]*(?:/[A-Za-z0-9_+-][A-Za-z0-9_.+-]*)*")
TOOL_FILES = ("local-agents.py", "agent_runtime.py", "agent_workflow.py", "agent_lean.py", "agent_capture.py")


def read_object(path):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f"Duplicate JSON field: {key}")
            value[key] = item
        return value

    with path.open("rb") as stream:
        raw = stream.read(512 * 1024 + 1)
    if len(raw) > 512 * 1024:
        raise ValueError("JSON file exceeds 512 KiB")
    value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def shape(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError(f"Expected exactly the portable fields {', '.join(required)}")


def matches(value, pattern):
    return isinstance(value, str) and bool(re.fullmatch(pattern, value))


def pinned_file(item, *, weight=False):
    shape(item, ("file", "sha256", "bytes") if weight else ("file", "sha256"), ("bytes",))
    name = item["file"]
    if (not matches(name, FILE_PATH) or len(name) > 240 or not matches(item["sha256"], HEX64)
            or ("bytes" in item and (type(item["bytes"]) is not int or not 0 < item["bytes"] <= 2**50))
            or (weight and not name.endswith(".gguf"))
            or (not weight and ("/" in name or not name.endswith((".zip", ".tar.zst", ".tar.gz"))))):
        raise ValueError("Expected a portable file and pinned SHA-256")


def release_source(value):
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.netloc != "github.com" or parts.query or parts.fragment
            or not matches(parts.path, r"/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/tag/[A-Za-z0-9_.-]+")):
        raise ValueError("Expected a versioned official GitHub release URL")


def portable_recipe(recipe):
    shape(recipe, ("version", "id", "runtime", "lean", "roles"))
    if type(recipe["version"]) is not int or recipe["version"] != 1 or not matches(recipe["id"], IDENTIFIER):
        raise ValueError("Unsupported portable recipe")
    runtime = recipe["runtime"]
    shape(runtime, ("kind", "source", "build"), ("windowsCuda124", "windowsVulkan"))
    if runtime["kind"] != "llama.cpp" or not matches(runtime["build"], r"b[0-9]{1,8}"):
        raise ValueError("Expected a pinned llama.cpp release")
    release_source(runtime["source"])
    if "windowsVulkan" in runtime:
        pinned_file(runtime["windowsVulkan"])
    if "windowsCuda124" in runtime:
        archives = runtime["windowsCuda124"]
        if not isinstance(archives, list) or len(archives) != 2:
            raise ValueError("Expected the CUDA executable and DLL archives")
        for archive in archives:
            pinned_file(archive)
    lean = recipe["lean"]
    shape(lean, ("version", "source", "standardLibrary"), ("windows",))
    if not matches(lean["version"], r"[0-9]+\.[0-9]+\.[0-9]+") or lean["standardLibrary"] != "core":
        raise ValueError("Expected a pinned Lean version and core library")
    release_source(lean["source"])
    if "windows" in lean:
        pinned_file(lean["windows"])
    shape(recipe["roles"], ROLES)
    for role in ROLES:
        profile = recipe["roles"][role]
        shape(profile, ("effort", "maxTokens", "timeoutSeconds", "model"))
        if (not matches(profile["effort"], IDENTIFIER)
                or type(profile["maxTokens"]) is not int or not 1 <= profile["maxTokens"] <= 32768
                or type(profile["timeoutSeconds"]) is not int or not 1 <= profile["timeoutSeconds"] <= 1800):
            raise ValueError("Invalid portable inference limits")
        model = profile["model"]
        shape(model, ("id", "artifactRepository", "revision", "quantization", "weights"))
        if (not matches(model["id"], MODEL_ID) or not matches(model["artifactRepository"], MODEL_ID)
                or not matches(model["revision"], r"[0-9a-f]{40}")
                or not matches(model["quantization"], r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
                or not isinstance(model["weights"], list) or not 1 <= len(model["weights"]) <= 64):
            raise ValueError("Expected identified GGUF model files at one immutable revision")
        for weight in model["weights"]:
            pinned_file(weight, weight=True)
    if recipe["roles"]["developer"]["model"]["id"] == recipe["roles"]["critic"]["model"]["id"]:
        raise ValueError("Developer and critic require different model IDs for independent local review")
    return recipe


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


def role_binding(recipe, host, role):
    from agent_runtime import parse_binding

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
    if facts["runtime"]["version"] != recipe["runtime"]["build"]:
        raise ValueError(f"{role}: installed runtime build differs from the portable recipe")
    binding = parse_binding(facts)
    if configured["effort"] not in facts["efforts"]:
        raise ValueError(f"{role}: the requested effort has no machine mapping")
    return {"binding": binding, "effort": configured["effort"], "model": configured["model"],
            "maxTokens": configured["maxTokens"], "timeoutSeconds": configured["timeoutSeconds"]}


def bindings(recipe_path, host_path):
    recipe = portable_recipe(read_object(recipe_path))
    host = read_object(host_path)
    if recipe.get("version") != 1 or host.get("version") != 1:
        raise ValueError("Unsupported recipe or machine-binding version")
    if set(recipe["roles"]) != set(ROLES) or set(host["bindings"]) != set(ROLES):
        raise ValueError("Configure exactly the researcher, developer and critic roles")
    profiles = {role: role_binding(recipe, host, role) for role in ROLES}
    return recipe, host, profiles


def doctor_report(recipe_path, host_path):
    """Report each role independently without running inference or changing bindings."""
    from agent_runtime import doctor

    recipe = portable_recipe(read_object(recipe_path))
    host = read_object(host_path)
    if host.get("version") != 1 or not isinstance(host.get("bindings"), dict):
        raise ValueError("Unsupported recipe or machine-binding version")
    roles = {}
    errors = (KeyError, TypeError, ValueError, RuntimeError, OSError, subprocess.SubprocessError)
    for role in ROLES:
        try:
            roles[role] = doctor(role_binding(recipe, host, role)["binding"])
        except errors as exc:
            roles[role] = {"status": "unavailable", "code": getattr(exc, "code", "invalid-binding"),
                           "detail": str(exc)}
    try:
        lean = checked_file(host["lean"]["path"], host["lean"]["sha256"])
        lean_version = managed_run('lean-version', [str(lean), '--version'], capture_output=True,
                                   check=True, text=True, timeout=20).stdout
        if f"Lean (version {recipe['lean']['version']}," not in lean_version:
            raise ValueError("Installed Lean build differs from the portable recipe")
        lean_result = lean_version.strip()
    except errors as exc:
        lean_result = {"status": "unavailable", "detail": str(exc)}
    result = {"lean": lean_result, "roles": roles}
    if isinstance(lean_result, dict) or any(role.get("status") == "unavailable" for role in roles.values()):
        result["status"] = "incomplete"
    return result


def critic_input(receipt, expected, task, recipe, lean_sha):
    """Read an immutable failed attempt. Capture still requires a journal pair."""
    from agent_capture import checked_receipt, _artifacts
    from agent_workflow import STAGES
    from workspace_layout import direct

    receipt = direct(filesystem_path(Path(receipt).absolute()))
    execution = read_object(direct(receipt.with_name("execution.json")))
    shape(execution, ("version", "recipe", "receiptSha256", "toolSha256"))
    shape(execution["toolSha256"], TOOL_FILES)
    if (receipt.name != "receipt.json" or not matches(expected, HEX64)
            or execution["version"] != 1 or execution["receiptSha256"] != expected
            or sha256(receipt) != expected or not all(matches(v, HEX64) for v in execution["toolSha256"].values())):
        raise ValueError("Original execution receipt changed")
    original = portable_recipe(execution["recipe"])
    # The failed critic produced no accepted verdict. Only its execution
    # limits may be adjusted without changing the identities of the roles.
    limits = ("timeoutSeconds", "maxTokens")
    adjusted = {**original["roles"]["critic"], **{k: recipe["roles"]["critic"][k] for k in limits}}
    if {**original, "roles": {**original["roles"], "critic": adjusted}} != recipe:
        raise ValueError("Changed role recipe requires a full run")
    old = checked_receipt(receipt, recipe=original, require_journal=False)
    if (old["id"] != receipt.parent.name or old["task"] != receipt.parent.parent.name
            or old["taskSha256"] != sha256(filesystem_path(task))
            or old["workflowSha256"] != execution["toolSha256"]["agent_workflow.py"]
            or old["status"] not in ("blocked", "interrupted")
            or [old["stages"][name]["status"] for name in STAGES] != ["completed"] * 3 + ["blocked"]):
        raise ValueError("Retry requires the same task stopped at its critic")
    retained = _artifacts(receipt.parent, old["artifacts"])
    if (retained["diagnostic.json"].get("stage") != "critic"
            or retained["lean-receipt.json"]["leanExecutableSha256"] != lean_sha
            or sha256(receipt) != expected):
        raise ValueError("Unverified prior stages or changed Lean binding")
    return old, retained, expected


def run(args):
    import dependency_graph as graph
    from agent_lean import verify
    from agent_review import verify_plan_before_run
    from agent_runtime import infer
    from agent_workflow import run_task

    verify_plan_before_run(args.checkout, args.task)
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

    def check_lean(term, policy, directory):
        if policy.get("version") != recipe["lean"]["version"]:
            raise ValueError("The approved theorem requires the recipe's pinned Lean version")
        return verify(lean, policy, term, directory)

    previous = getattr(args, "retry_critic", None)
    expected = getattr(args, "receipt_sha256", None)
    if (previous is None) != (expected is None):
        raise ValueError("Provide both --retry-critic and --receipt-sha256")
    prior = critic_input(previous, expected, args.task, recipe, host["lean"]["sha256"]) if previous else None
    result = run_task(args.task, args.checkout, args.runs, profiles, complete, check_lean, retry_critic=prior)
    receipt = filesystem_path(Path(result["receiptPath"]))
    atomic_write(receipt.parent / "execution.json", json.dumps({
        "version": 1,
        "recipe": recipe,
        "receiptSha256": sha256(receipt),
        "toolSha256": {name: sha256(Path(__file__).with_name(name)) for name in TOOL_FILES},
    }, ensure_ascii=True, indent=2) + "\n")
    return result


def git(checkout, *args):
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(checkout), "-c",
                                    "core.fsmonitor=false", *args], text=True,
                                   encoding="utf-8", env=env, timeout=20,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).strip()


def plan_install(args):
    from agent_runtime import machine_resources, preflight

    recipe = portable_recipe(read_object(args.recipe))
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
    result = {"status": "binding-required" if free >= required else "insufficient-disk",
              "resources": machine_resources(), "availableBytes": free, "requiredBytes": required,
              "runtime": recipe["runtime"], "lean": recipe["lean"], "weights": planned}
    if args.host and free >= required:
        _, _, profiles = bindings(args.recipe, args.host)
        result["roles"] = {role: preflight(profile["binding"], root) for role, profile in profiles.items()}
        result["status"] = "resource-check-passed"
    return result


def capture(args):
    from agent_capture import portable_receipt

    project = args.project
    if not IDENTIFIER.fullmatch(project):
        raise ValueError("Invalid project ID")
    receipt = filesystem_path(args.receipt).resolve(strict=True)
    if receipt.name != "receipt.json":
        raise ValueError("Select the terminal receipt.json")
    execution_path = receipt.with_name("execution.json")
    if execution_path.resolve(strict=True).parent != receipt.parent:
        raise ValueError("Execution record must be inside the attempt directory")
    execution = read_object(execution_path)
    shape(execution, ("version", "recipe", "receiptSha256", "toolSha256"))
    if type(execution["version"]) is not int or execution["version"] != 1:
        raise ValueError("Unsupported execution record")
    shape(execution["toolSha256"], TOOL_FILES)
    if not all(matches(digest, HEX64) for digest in execution["toolSha256"].values()):
        raise ValueError("Execution tool identities must be SHA-256 digests")
    if execution["receiptSha256"] != sha256(receipt):
        raise ValueError("Execution does not bind the selected receipt")
    run_data = portable_receipt(receipt, recipe=portable_recipe(execution["recipe"]))
    run_id = run_data["id"]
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
    target = filesystem_path(destination)
    if target.parent.resolve() != target.parent:
        raise ValueError("Journal run records must use regular project directories")
    target.parent.mkdir(parents=True, exist_ok=True)
    if git(checkout, "rev-parse", "HEAD") != journal_sha:
        raise ValueError("Journal advanced during capture")
    record = {"version": 1, "disposition": "recorded-for-review",
              "receipt": run_data, "execution": execution}
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(record, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
    return {"status": "recorded-for-review", "path": str(destination), "sha256": sha256(target)}


def add_commands(parser):
    commands = parser.add_subparsers(dest="command", required=True)
    describe = commands.add_parser("recipe", help="Print a portable model recipe")
    prepare = commands.add_parser("plan-install", help="Inspect local resources and list pinned downloads")
    prepare.add_argument("--directory", type=Path, required=True)
    prepare.add_argument("--host", type=Path, help="Check the planned machine bindings before downloading")
    inspect = commands.add_parser("doctor", help="Validate bindings and probe this machine")
    execute = commands.add_parser("run", help="Run research, Lean, development and local critique")
    execute.add_argument("--task", type=Path, required=True)
    execute.add_argument("--checkout", type=Path, required=True)
    execute.add_argument("--runs", type=Path, required=True)
    execute.add_argument("--retry-critic", type=Path, help="Original receipt.json after a failed critique")
    execute.add_argument("--receipt-sha256", help="Pinned SHA-256 of the failed receipt")
    for command in (describe, prepare, inspect, execute):
        command.add_argument("--recipe", type=Path, default=RECIPE_FILE)
    for command in (inspect, execute):
        command.add_argument("--host", type=Path, required=True)
    record = commands.add_parser("capture", help="Write a reviewed run receipt into its journal")
    record.add_argument("--receipt", type=Path, required=True)
    record.add_argument("--journal-checkout", type=Path, required=True)
    record.add_argument("--project", required=True)
    compose = commands.add_parser("compose", help="Combine disjoint model-reviewed edits against one exact plan")
    compose.add_argument("--manifest", type=Path, required=True)
    compose.add_argument("--runs", type=Path, required=True)
    request = commands.add_parser("request-review", help="Prepare an exact candidate for an independent primary agent")
    complete = commands.add_parser("complete-review", help="Record the independent primary agent's critique")
    for command in (request, complete):
        command.add_argument("--record", type=Path, required=True)
        command.add_argument("--checkout", type=Path, required=True)
        command.add_argument("--receipt", type=Path, required=True)
        command.add_argument("--journal-checkout", type=Path, required=True)
        command.add_argument("--project", required=True)
    request.add_argument("--reviewer", required=True)
    request.add_argument("--model", required=True)
    request.add_argument("--effort")
    request.add_argument("--output", type=Path, required=True)
    complete.add_argument("--request", type=Path, required=True)
    complete.add_argument("--response", type=Path, required=True)
    complete.add_argument("--evidence", required=True)
    return commands


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_commands(parser)
    args = parser.parse_args(argv)
    try:
        require_local_execution()
        if args.command == "recipe":
            result = portable_recipe(read_object(args.recipe))
        elif args.command == "plan-install":
            result = plan_install(args)
        elif args.command == "capture":
            result = capture(args)
        elif args.command == "compose":
            from agent_composition import compose

            result = compose(args)
        elif args.command in {"request-review", "complete-review"}:
            import agent_review

            command = agent_review.request_review if args.command == "request-review" else agent_review.complete_review
            result = command(args)
        elif args.command == "doctor":
            result = doctor_report(args.recipe, args.host)
        else:
            result = run(args)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 1 if result.get("status") in {"insufficient-disk", "revision-requested", "incomplete"} or (
            args.command == "run" and result["status"] != "pending-review") else 0
    except (KeyError, TypeError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
