"""Validate the artifacts and portable fields of a locally reviewed agent attempt."""

from datetime import datetime
import math
import re

import agent_runtime as runtime
import agent_workflow as workflow
import dependency_graph as graph
from storage_io import filesystem_path


UUID = re.compile(r"[0-9a-f]{32}")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,239}")
BUILD = re.compile(r"b[0-9]{1,8}")
LIMIT = workflow.MAX_ARTIFACT_BYTES
COMPLETED = {"pending-review", "revision-requested"}
FAILED = {"blocked", "stale", "interrupted"}
ROLE_OUTPUTS = {
    "researcher": {"researcher-response.json"},
    "lean": {"lean-receipt.json"},
    "developer": {"developer-response.json", "development-proposal.json"},
    "critic": {"critic-response.json"},
}
FLAGS = ("targetTypechecked", "negativeTargetTypechecked", "proofAccepted", "negativeControlRejected")


def _pattern(value, pattern, label):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {label} in portable receipt")
    return value


def _number(value, label, *, integer=False, optional=False):
    if value is None and optional:
        return
    if (type(value) is not int and (integer or type(value) is not float)
            or not 0 <= value < 2**53 or not math.isfinite(value)):
        raise ValueError(f"Invalid {label} in portable receipt")


def _time(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Receipt timestamps must include a time offset")
    return parsed


def _artifact(entry):
    workflow._shape(entry, ("filename", "sha256", "bytes"))
    _pattern(entry["filename"], NAME, "artifact basename")
    _pattern(entry["sha256"], graph.DIGEST, "artifact hash")
    _number(entry["bytes"], "artifact size", integer=True)


def _resources(value, *, requirements=False):
    workflow._shape(value, ("os", "machine", "ramMiB", "vramMiB", "diskMiB"))
    _pattern(value["os"], NAME, "host OS")
    _pattern(value["machine"], NAME, "host architecture")
    for name in ("ramMiB", "vramMiB", "diskMiB"):
        _number(value[name], name, integer=True, optional=not requirements)


def _runtime(facts, configured, *, completed):
    workflow._shape(
        facts,
        ("profile", "selectedModel", "selectedRuntime", "placement", "effort", "maxTokens",
         "timeoutSeconds", "structuredOutput", "status", "durationSeconds"),
        ("resourcesBeforeStart", "requirements", "model", "runtime", "template", "startupSeconds",
         "inferenceSeconds", "peakWorkingSetMiB", "usage", "resourceTicket"),
    )
    configured_model = configured["model"]
    model = {key: configured_model[key] for key in ("id", "artifactRepository", "revision", "quantization")}
    if (facts["selectedModel"] != model or facts["maxTokens"] != configured["maxTokens"]
            or facts["timeoutSeconds"] != configured["timeoutSeconds"] or facts["structuredOutput"] is not True):
        raise ValueError("Runtime facts differ from the approved role recipe")
    _pattern(facts["profile"], NAME, "profile ID")
    _pattern(facts["selectedRuntime"], BUILD, "runtime build")
    _pattern(facts["status"], NAME, "runtime status")
    if "resourceTicket" in facts:
        _pattern(facts["resourceTicket"], re.compile(r"[0-9a-f]{32}"), "resource ticket")
    _number(facts["durationSeconds"], "runtime duration")
    _number(facts["timeoutSeconds"], "runtime timeout")
    _number(facts["maxTokens"], "maximum tokens", integer=True)
    placement, template = runtime._placement(facts["placement"])
    if placement != facts["placement"] or template is not None:
        raise ValueError("Runtime placement must contain only portable settings")
    effort = facts["effort"]
    workflow._shape(effort, ("requested", "applied", "status"))
    if (effort["requested"] != configured["effort"]
            or effort["status"] != ("mapped" if effort["applied"] else "runtime-default")):
        raise ValueError("Runtime effort differs from the approved role recipe")
    runtime._efforts({"default": {}, effort["requested"]: effort["applied"]})

    if completed and facts["status"] != "completed":
        raise ValueError("A completed role requires a successful inference")
    identity = {"model", "runtime", "template"} & facts.keys()
    performance = {"startupSeconds", "inferenceSeconds", "peakWorkingSetMiB", "usage"} & facts.keys()
    if facts["status"] == "completed" and (len(identity) != 3 or len(performance) != 4
                                           or "resourcesBeforeStart" not in facts):
        raise ValueError("Completed inference is missing measured runtime provenance")
    if "resourcesBeforeStart" in facts:
        _resources(facts["resourcesBeforeStart"])
    if "requirements" in facts:
        _resources(facts["requirements"], requirements=True)
    if identity:
        if len(identity) != 3:
            raise ValueError("Incomplete verified model and runtime identity")
        weights = [
            {"filename": weight["file"].rsplit("/", 1)[-1], "sha256": weight["sha256"], "bytes": weight["bytes"]}
            for weight in configured_model["weights"]
        ]
        if facts["model"] != {**model, "weights": weights}:
            raise ValueError("Verified runtime weights differ from the approved recipe")
        for artifact in weights:
            _artifact(artifact)
        binding = facts["runtime"]
        workflow._shape(binding, ("kind", "version", "executable", "libraries", "commit"))
        if binding["kind"] != "llama.cpp" or binding["version"] != facts["selectedRuntime"]:
            raise ValueError("Verified runtime build differs from the selected build")
        if not isinstance(binding["libraries"], list) or len(binding["libraries"]) > 128:
            raise ValueError("Invalid verified runtime library list")
        _pattern(binding["commit"], re.compile(r"[0-9a-f]{7,64}"), "runtime commit")
        _artifact(binding["executable"])
        for artifact in binding["libraries"]:
            _artifact(artifact)
        if facts["template"] is not None:
            _artifact(facts["template"])
    for key in performance - {"usage"}:
        _number(facts[key], key, integer=key == "peakWorkingSetMiB", optional=key == "peakWorkingSetMiB")
    if "usage" in performance:
        workflow._shape(facts["usage"], (), ("prompt_tokens", "completion_tokens", "total_tokens"))
        for key, value in facts["usage"].items():
            _number(value, key, integer=True)


def _read(path):
    if path.is_symlink():
        raise ValueError(f"Select a regular local receipt artifact: {path.name}")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError(f"Receipt artifact exceeds the byte limit: {path.name}")
    return raw


def _artifacts(directory, reference):
    possible = {"task.json", "diagnostic.json", "source-blobs.json"} | set().union(*ROLE_OUTPUTS.values())
    workflow._shape(reference, ("task.json",), possible)
    checked = {}
    for name, digest in reference.items():
        _pattern(digest, graph.DIGEST, "run artifact hash")
        blob = _read(directory / name)
        if graph.digest(blob) != digest:
            raise ValueError(f"Run artifact does not match its receipt: {name}")
        checked[name] = graph.parse(blob)
    return checked


def _stages(stages, artifacts, recipe, *, status, start, end):
    workflow._shape(stages, workflow.STAGES)
    reached = []
    previous_end = start
    stopped = False
    for name in workflow.STAGES:
        stage = stages[name]
        if stage == {"status": "not-run"}:
            stopped = True
            if ROLE_OUTPUTS[name] & artifacts.keys():
                raise ValueError(f"The unstarted {name} stage has output artifacts")
            continue
        digests = ("policySha256", "proofTermSha256") if name == "lean" else (
            "promptSha256", "systemSha256", "schemaSha256")
        optional = () if name == "lean" else ("runtime",)
        workflow._shape(stage, ("status", "startedAt", "endedAt", *digests), optional)
        if (stopped or stage["status"] not in {"completed", "blocked"}
                or not previous_end <= _time(stage["startedAt"]) <= _time(stage["endedAt"]) <= end):
            raise ValueError("Run stages are out of order or incomplete")
        previous_end = _time(stage["endedAt"])
        stopped = stage["status"] == "blocked"
        for key in digests:
            _pattern(stage[key], graph.DIGEST, key)
        if not stopped and not ROLE_OUTPUTS[name] <= artifacts.keys():
            raise ValueError(f"Completed {name} stage is missing artifact evidence")
        if name != "lean":
            if not stopped and "runtime" not in stage:
                raise ValueError(f"Completed {name} stage is missing runtime provenance")
            if "runtime" in stage:
                _runtime(stage["runtime"], recipe["roles"][name], completed=not stopped)
        if not stopped:
            reached.append(name)
    if status in COMPLETED and tuple(reached) != workflow.STAGES:
        raise ValueError("A terminal review requires every stage in order")
    return reached


def _check_outputs(artifacts, reached, stages, task, required_edges, inputs, status, recipe):
    if "researcher" in reached:
        research = workflow._research(artifacts["researcher-response.json"], task["graphScope"], required_edges)
    if "lean" in reached:
        term = workflow._hash(research["proofTerm"])
        policy = workflow._hash(graph.compact(task["lean"]))
        proof = artifacts["lean-receipt.json"]
        if (not isinstance(proof, dict) or proof.get("method") != "lean-kernel" or proof.get("status") != "verified"
                or proof.get("proofTermSha256") != term or stages["lean"]["proofTermSha256"] != term
                or proof.get("policySha256") != policy or stages["lean"]["policySha256"] != policy
                or proof.get("leanVersion") != task["lean"]["version"]
                or not all(proof.get(flag) is True for flag in FLAGS)):
            raise ValueError("Lean receipt does not verify the exact approved proof and negative control")
        if recipe["lean"]["version"] != proof["leanVersion"]:
            raise ValueError("Lean runtime differs from the portable recipe")
        _pattern(proof.get("leanExecutableSha256"), graph.DIGEST, "Lean executable hash")
    if "developer" in reached:
        proposal = workflow._development(artifacts["developer-response.json"], task["allowedChanges"], inputs,
                                         slices=task.get("sourceSlices"), bases=artifacts.get("source-blobs.json"))
        if proposal != artifacts["development-proposal.json"]:
            raise ValueError("Development artifact does not match the exact role output and source inputs")
    if "critic" in reached:
        verdict = workflow._critique(artifacts["critic-response.json"], {"", *(f["path"] for f in proposal["files"])})
        if status in COMPLETED and verdict["verdict"] != ("ready" if status == "pending-review" else "revise"):
            raise ValueError("Recorded disposition does not agree with the critic")


def prefix_digest(receipt):
    """Bind the exact saved stages, including original runtime identities and times."""
    names = {"task.json", "source-blobs.json"} | set().union(*(ROLE_OUTPUTS[n] for n in workflow.STAGES[:-1]))
    return workflow._hash(graph.compact({
        "inputs": receipt["inputs"],
        "contract": receipt["roleContractSha256"],
        "stages": {k: receipt["stages"][k] for k in workflow.STAGES[:-1]},
        "artifacts": {k: v for k, v in receipt["artifacts"].items() if k in names},
    }))


def portable_receipt(receipt_path, *, recipe):
    return checked_receipt(receipt_path, recipe=recipe, require_journal=True)


def checked_receipt(receipt_path, *, recipe, require_journal):
    """Read recorded evidence and admit only validated, relative and bounded run metadata."""
    receipt_path = filesystem_path(receipt_path)
    receipt = graph.parse(_read(receipt_path))
    workflow._shape(
        receipt,
        ("version", "id", "task", "product", "baseline", "taskSha256", "roleContractSha256", "workflowSha256",
         "startedAt", "endedAt", "status", "inputs", "artifacts", "stages"),
        ("parentRun", "approvedPlan", "declaredJournal", "criticRetry"),
    )
    status = receipt["status"]
    if type(receipt["version"]) is not int or receipt["version"] != 1 or status not in COMPLETED | FAILED:
        raise ValueError("Expected terminal version 1 agent evidence")
    _pattern(receipt["id"], UUID, "run ID")
    for key in ("taskSha256", "roleContractSha256", "workflowSha256"):
        _pattern(receipt[key], graph.DIGEST, key)
    if "parentRun" in receipt:
        _pattern(receipt["parentRun"], NAME, "parent run ID")
    start, end = _time(receipt["startedAt"]), _time(receipt["endedAt"])
    if start > end:
        raise ValueError("Receipt timestamps are out of order")

    artifacts = _artifacts(receipt_path.parent, receipt["artifacts"])
    if ("diagnostic.json" in artifacts) != (status in FAILED):
        raise ValueError("The terminal disposition and diagnostic evidence disagree")
    task, task_text, required_edges = workflow._read_task(receipt_path.with_name("task.json"))
    if (require_journal and "journal" not in task or
            ("declaredJournal" in receipt) != ("journal" in task) or
            receipt.get("declaredJournal") != task.get("journal")):
        raise ValueError("Receipt does not bind the exact task and journal pair")
    if (artifacts["task.json"] != task or receipt["taskSha256"] != workflow._hash(task_text)
            or receipt["taskSha256"] != receipt["artifacts"]["task.json"]
            or any(receipt[name] != task[source] for name, source in (
                ("task", "id"), ("product", "product"), ("baseline", "baseline")))
            or receipt.get("parentRun") != task.get("parentRun")
            or receipt.get("approvedPlan") != task.get("plan")):
        raise ValueError("Receipt does not bind the exact task and journal pair")
    reached = _stages(receipt["stages"], artifacts, recipe, status=status, start=start, end=end)
    if "criticRetry" in receipt:
        link = receipt["criticRetry"]
        workflow._shape(link, ("run", "receiptSha256", "prefixSha256", "startedAt"))
        _pattern(link["run"], UUID, "original attempt")
        _pattern(link["receiptSha256"], graph.DIGEST, "original receipt hash")
        resumed = _time(link["startedAt"])
        if (link["run"] == receipt["id"] or tuple(reached[:3]) != workflow.STAGES[:-1]
                or prefix_digest(receipt) != link["prefixSha256"]
                or not _time(receipt["stages"]["developer"]["endedAt"]) <= resumed <= end
                or resumed > _time(receipt["stages"]["critic"].get("startedAt", receipt["endedAt"]))):
            raise ValueError("Critic retry differs from its recorded prior stages")
    inputs = receipt["inputs"]
    expected = set(task["inputs"] + task["allowedChanges"])
    if not isinstance(inputs, dict) or (bool(inputs) or reached) and inputs.keys() != expected:
        raise ValueError("Source input receipt does not match the task scope")
    for path, item in inputs.items():
        if item is None and path not in task["inputs"]:
            continue
        workflow._shape(item, ("oid", "sha256", "bytes"))
        _pattern(item["oid"], graph.COMMIT, "Git blob hash")
        _pattern(item["sha256"], graph.DIGEST, "source hash")
        _number(item["bytes"], "source byte count", integer=True)
    if "source-blobs.json" in artifacts:
        if "sourceSlices" not in task:
            raise ValueError("Unexpected partial-source artifact in a whole-file task")
        workflow._check_bases(task, inputs, artifacts["source-blobs.json"])
    elif "sourceSlices" in task and (reached or receipt["stages"]["researcher"]["status"] != "not-run"):
        raise ValueError("The sliced task lacks its original Git blobs")
    _check_outputs(artifacts, reached, receipt["stages"], task, required_edges, inputs, status, recipe)
    return receipt
