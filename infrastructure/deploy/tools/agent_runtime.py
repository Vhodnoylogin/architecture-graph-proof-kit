"""Machine-local llama.cpp binding and finite inference."""

from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import math
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path

from host_resources import attach_windows_job
from resource_manager import Resources, acquire, run as managed_run


_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_REPO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_REVISION = re.compile(r"[0-9a-f]{40,64}")
_SHARD = re.compile(r"(.+)-(\d{5})-of-(\d{5})\.gguf", re.IGNORECASE)
_LIBRARY = re.compile(r"[a-zA-Z0-9_.+-]+\.(?:dll|dylib|so(?:\.\d+)*)", re.IGNORECASE)
_HOST = "127.0.0.1"
_MAX_HTTP_BYTES = 2 * 1024 * 1024
_VERSION_LINE = re.compile(
    r"^version: (?:[^\r\n]+ \(build )?(\d+)(?:, commit | \()([0-9a-f]+)\)",
    re.MULTILINE,
)
_PLACEMENT_FLAGS = {
    "contextTokens": "--ctx-size",
    "gpuLayers": "--n-gpu-layers",
    "cpuMoeLayers": "--n-cpu-moe",
    "threads": "--threads",
    "batchTokens": "--batch-size",
    "microBatchTokens": "--ubatch-size",
    "fit": "--fit",
    "cacheTypeK": "--cache-type-k",
    "cacheTypeV": "--cache-type-v",
    "flashAttention": "--flash-attn",
    "lazyMode": "--lazy-mode",
    "device": "--device",
}


class RuntimeFailure(ValueError):
    def __init__(self, message: str, *, code: str = "unavailable"):
        super().__init__(message)
        self.code = code
        self.provenance: dict = {}
        self.diagnostics = ""


def _object(value, required: set[str], label: str, optional=()) -> dict:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - set(optional):
        raise ValueError(f"Invalid {label} fields")
    return value


def _identifier(value, pattern: re.Pattern, label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {label}")
    return value


def _integer(value, low: int, high: int, label: str) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


def _choice(value, values: tuple, label: str):
    if value not in values:
        raise ValueError(f"Invalid {label}")
    return value


def _canonical_machine(value: str) -> str:
    machine = value.lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)


@dataclass(frozen=True)
class Artifact:
    path: Path
    sha256: str

    @classmethod
    def parse(cls, value) -> Artifact:
        data = _object(value, {"path", "sha256"}, "artifact")
        if not isinstance(data["path"], str):
            raise ValueError("Artifact path must be absolute and local")
        path = Path(data["path"])
        if not path.is_absolute() or path.as_posix().startswith("//"):
            raise ValueError("Artifact path must be absolute and local")
        return cls(path, _identifier(data["sha256"], _SHA256, "artifact SHA-256"))

    def verify(self, deadline: float = math.inf) -> dict:
        if not self.path.is_file() or self.path.resolve().as_posix().startswith("//"):
            raise RuntimeFailure(f"Local artifact is missing or remote: {self.path.name}")
        digest = hashlib.sha256()
        size = 0
        with self.path.open("rb") as stream:
            if self.path.suffix.lower() == ".gguf" and stream.read(4) != b"GGUF":
                raise RuntimeFailure(f"Artifact is not a GGUF file: {self.path.name}", code="artifact-mismatch")
            stream.seek(0)
            for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                _remaining(deadline)
                digest.update(block)
                size += len(block)
        if digest.hexdigest() != self.sha256:
            raise RuntimeFailure(f"Artifact checksum mismatch: {self.path.name}", code="artifact-mismatch")
        return {"filename": self.path.name, "sha256": self.sha256, "bytes": size}


@dataclass(frozen=True)
class Binding:
    profile: str
    model: dict
    weights: tuple[Artifact, ...]
    runtime_version: str
    executable: Artifact
    libraries: tuple[Artifact, ...]
    placement: dict
    template: Artifact | None
    requirements: dict
    efforts: dict


def _weights(entries) -> tuple[Artifact, ...]:
    if not isinstance(entries, list) or not 1 <= len(entries) <= 64:
        raise ValueError("A weight binding must contain 1–64 GGUF files")
    weights = tuple(Artifact.parse(entry) for entry in entries)
    first = weights[0].path
    match = _SHARD.fullmatch(first.name)
    if match:
        stem = match[1]
        expected = [first.parent / f"{stem}-{index:05}-of-{len(weights):05}.gguf" for index in range(1, len(weights) + 1)]
        if len(weights) < 2 or [weight.path for weight in weights] != expected:
            raise ValueError("GGUF shards must be complete, ordered and colocated")
    elif len(weights) != 1 or first.suffix.lower() != ".gguf":
        raise ValueError("Expected a GGUF or an ordered list of standard GGUF shards")
    return weights


def _placement(value) -> tuple[dict, Artifact | None]:
    options = dict(_object(
        value, {"contextTokens", "gpuLayers"}, "placement",
        set(_PLACEMENT_FLAGS) | {"startupSeconds", "systemMessage", "template", "gpuIndex", "temperature", "seed"},
    ))
    _integer(options["contextTokens"], 512, 131072, "contextTokens")
    _integer(options["gpuLayers"], 0, 999, "gpuLayers")
    for key in ("cpuMoeLayers", "threads", "batchTokens", "microBatchTokens"):
        if key in options:
            _integer(options[key], int(key != "cpuMoeLayers"), 65536, key)
    options.setdefault("startupSeconds", 180)
    options.setdefault("systemMessage", "separate")
    options.setdefault("gpuIndex", 0)
    options.setdefault("temperature", 0)
    options.setdefault("seed", 42)
    _integer(options["startupSeconds"], 1, 1800, "startupSeconds")
    _integer(options["gpuIndex"], 0, 63, "gpuIndex")
    _integer(options["seed"], 0, 2**32 - 2, "seed")
    _choice(options["systemMessage"], ("separate", "prepend"), "systemMessage")
    if "device" in options:
        supported_devices = re.compile(r"(?:CUDA|Vulkan|ROCm|HIP|SYCL)\d{1,2}|Metal")
        _identifier(options["device"], supported_devices, "native GPU device")
        if not options["gpuLayers"]:
            raise ValueError("A GPU device requires nonzero gpuLayers")
    for key, values in (
        ("fit", ("on", "off")), ("flashAttention", ("on", "off", "auto")),
        ("lazyMode", ("on", "off", "auto")),
        ("cacheTypeK", ("f16", "q8_0", "q4_0")), ("cacheTypeV", ("f16", "q8_0", "q4_0")),
    ):
        if key in options:
            _choice(options[key], values, key)
    temperature = options["temperature"]
    if type(temperature) not in (int, float) or not 0 <= temperature <= 2:
        raise ValueError("temperature must be a number from 0 to 2")
    template = Artifact.parse(options.pop("template")) if "template" in options else None
    return options, template


def _efforts(value) -> dict:
    if not isinstance(value, dict) or "default" not in value or len(value) > 12:
        raise ValueError("A binding requires a default effort mapping")
    mapping = {}
    for effort, entry in value.items():
        _identifier(effort, _ID, "effort")
        entry = _object(entry, set(), "effort mapping", {"reasoningBudget", "reasoningEffort", "chatTemplateKwargs"})
        if "reasoningBudget" in entry:
            _integer(entry["reasoningBudget"], 0, 32768, "reasoningBudget")
        if "reasoningEffort" in entry:
            _identifier(entry["reasoningEffort"], _ID, "native reasoning effort")
        kwargs = _object(entry.get("chatTemplateKwargs", {}), set(), "chat template parameters",
                         {"enable_thinking", "reasoning_strength", "reasoning_effort"})
        for key, parameter in kwargs.items():
            if key == "enable_thinking":
                if type(parameter) is not bool:
                    raise ValueError("enable_thinking must be a boolean")
            else:
                _identifier(parameter, _ID, "native reasoning parameter")
        if effort != "default" and not entry:
            raise ValueError(f"Custom effort {effort} requires an explicit mapping")
        mapping[effort] = entry
    return mapping


def load_binding(path: Path) -> Binding:
    with path.open("rb") as stream:
        raw = stream.read(131073)
    if len(raw) > 131072:
        raise ValueError("Machine binding exceeds 128 KiB")
    return parse_binding(json.loads(raw.decode("utf-8-sig")))


def parse_binding(value: dict) -> Binding:
    data = _object(value, {
        "version", "profile", "model", "runtime", "placement", "requirements", "efforts",
    }, "machine binding")
    _integer(data["version"], 1, 1, "binding version")
    model = dict(_object(data["model"], {"id", "artifactRepository", "revision", "quantization", "weights"}, "model"))
    _identifier(model["id"], _REPO, "canonical model ID")
    _identifier(model["artifactRepository"], _REPO, "artifact repository")
    _identifier(model["revision"], _REVISION, "immutable model revision")
    _identifier(model["quantization"], _ID, "model quantization")
    weights = _weights(model.pop("weights"))
    runtime = _object(data["runtime"], {"kind", "version", "executable"}, "runtime", {"libraries"})
    _choice(runtime["kind"], ("llama.cpp",), "runtime kind")
    executable = Artifact.parse(runtime["executable"])
    expected_name = "llama-server.exe" if os.name == "nt" else "llama-server"
    if executable.path.name.lower() != expected_name:
        raise ValueError("The runtime executable must be native llama-server")
    libraries = runtime.get("libraries", {})
    if not isinstance(libraries, dict):
        raise ValueError("Runtime libraries must map adjacent filenames to SHA-256")
    verified_libraries = tuple(Artifact(
        executable.path.parent / _identifier(name, _LIBRARY, "runtime library name"),
        _identifier(sha256, _SHA256, "runtime library SHA-256"),
    ) for name, sha256 in sorted(libraries.items()))
    requirements = _object(data["requirements"], {"os", "machine", "ramMiB", "vramMiB", "diskMiB"}, "host requirements")
    _choice(requirements["os"], ("Windows", "Linux", "Darwin"), "host OS")
    _identifier(requirements["machine"], _ID, "host machine type")
    for key in ("ramMiB", "vramMiB", "diskMiB"):
        _integer(requirements[key], 0, 4 * 1024 * 1024, key)
    placement, template = _placement(data["placement"])
    runtime_version = _identifier(runtime["version"], re.compile(r"b[0-9]{1,8}"), "runtime release tag")
    return Binding(
        _identifier(data["profile"], _ID, "profile"), model, weights,
        runtime_version, executable, verified_libraries,
        placement, template, requirements, _efforts(data["efforts"]),
    )


def _ram_mib() -> int | None:
    if platform.system() == "Windows":
        # MEMORYSTATUSEX: two DWORDs followed by seven DWORDLONGs.
        buffer = (ctypes.c_ulonglong * 8)()
        buffer[0] = ctypes.sizeof(buffer)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(buffer)):
            return buffer[2] // (1024 * 1024)
    if platform.system() == "Linux":
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    if platform.system() == "Darwin":
        try:
            vm_stat = subprocess.check_output(["/usr/bin/vm_stat"], timeout=5, text=True)
            page_size = re.search(r"page size of (\d+) bytes", vm_stat)
            free = re.search(r"^Pages free:\s+(\d+)", vm_stat, re.MULTILINE)
            inactive = re.search(r"^Pages inactive:\s+(\d+)", vm_stat, re.MULTILINE)
            if page_size and free and inactive:
                return int(page_size[1]) * (int(free[1]) + int(inactive[1])) // (1024 * 1024)
        except (OSError, subprocess.SubprocessError):
            return None
    return None


def _vram_mib(index: int) -> int | None:
    program = shutil.which("nvidia-smi")
    if not program:
        return None
    try:
        return int(subprocess.check_output(
            [program, f"--id={index}", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL, timeout=5, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def machine_resources(gpu_index: int = 0) -> dict:
    """Report available host memory without requiring an installed model."""
    _integer(gpu_index, 0, 63, "gpu_index")
    return {
        "os": platform.system(), "machine": _canonical_machine(platform.machine()),
        "logicalCpuCount": os.cpu_count(), "ramMiB": _ram_mib(), "vramMiB": _vram_mib(gpu_index),
    }


def preflight(binding: Binding, directory: Path | None = None, *, check_memory=True) -> dict:
    """Check host resources, optionally before model and runtime files exist."""
    system, machine = platform.system(), _canonical_machine(platform.machine())
    target = binding.requirements
    if (system, machine) != (target["os"], _canonical_machine(target["machine"])):
        raise RuntimeFailure(f"Binding requires {target['os']} / {target['machine']}; host is {system} / {machine}")
    measured = {
        "ramMiB": _ram_mib(),
        "vramMiB": _vram_mib(binding.placement["gpuIndex"]) if binding.placement["gpuLayers"] else None,
        "diskMiB": min(shutil.disk_usage(path).free // (1024 * 1024) for path in (
            (directory,) if directory is not None else
            tuple(artifact.path.parent for artifact in (binding.executable, *binding.weights))
        )),
    }
    for key, available in measured.items():
        if (key == "diskMiB" or check_memory) and target[key] and (available is None or available < target[key]):
            summary = f"{available} MiB available" if available is not None else "availability could not be measured"
            raise RuntimeFailure(f"{key} requires {target[key]} MiB; {summary}", code="insufficient-resources")
    return {"os": system, "machine": machine, **measured}


def _verified(binding: Binding, deadline: float) -> dict:
    expected = {artifact.path.name for artifact in binding.libraries}
    found = {path.name for path in binding.executable.path.parent.iterdir() if _LIBRARY.fullmatch(path.name)}
    if found != expected:
        raise RuntimeFailure("Swapping or adding adjacent runtime libraries requires a checked binding", code="artifact-mismatch")
    identity = {
        "model": {**binding.model, "weights": [artifact.verify(deadline) for artifact in binding.weights]},
        "runtime": {
            "kind": "llama.cpp", "version": binding.runtime_version,
            "executable": binding.executable.verify(deadline),
            "libraries": [artifact.verify(deadline) for artifact in binding.libraries],
        },
        "template": binding.template.verify(deadline) if binding.template else None,
    }
    try:
        version = managed_run(
            "llama-version", [str(binding.executable.path), "--version"], env=_process_env(binding),
            cwd=binding.executable.path.parent, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, check=True,
            timeout=min(15, _remaining(deadline)), encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        failure = RuntimeFailure("Could not read the native runtime version", code="version-unavailable")
        if isinstance(exc, subprocess.CalledProcessError):
            failure.diagnostics = exc.stdout[-8192:]
        raise failure from exc
    match = _VERSION_LINE.search(version)
    if not match or f"b{match[1]}" != binding.runtime_version:
        failure = RuntimeFailure(f"Native runtime does not report {binding.runtime_version}", code="version-mismatch")
        failure.diagnostics = version[-8192:]
        raise failure
    identity["runtime"]["commit"] = match[2]
    return identity


def doctor(binding: Binding) -> dict:
    """Check immutable files and host requirements without starting the inference server."""
    return {"profile": binding.profile, "resources": preflight(binding), **_verified(binding, math.inf)}


def _remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise RuntimeFailure("Local inference exceeded its time limit", code="timeout")
    return seconds


def _process_env(binding: Binding) -> dict[str, str]:
    # Inherited LLAMA_ARG_* and loader variables could enable unrequested capabilities.
    allowed = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    directory = str(binding.executable.path.parent)
    env["PATH"] = directory
    if os.name == "nt" and "SYSTEMROOT" in env:
        env["PATH"] += os.pathsep + str(Path(env["SYSTEMROOT"]) / "System32")
    if platform.system() == "Linux":
        env["LD_LIBRARY_PATH"] = directory
    env["CUDA_VISIBLE_DEVICES"] = str(binding.placement["gpuIndex"])
    return env


def _server_command(binding: Binding, port: int, alias: str, key_file: Path, settings: dict) -> list[str]:
    args = [
        str(binding.executable.path), "--model", str(binding.weights[0].path),
        "--host", _HOST, "--port", str(port), "--alias", alias, "--api-key-file", str(key_file),
        "--parallel", "1", "--no-webui", "--jinja", "--no-slots", "--no-context-shift", "--no-cache-prompt",
        "--no-mmproj", "--split-mode", "none",
    ]
    for key, flag in _PLACEMENT_FLAGS.items():
        if key in binding.placement:
            args.extend([flag, str(binding.placement[key])])
    if "threads" in binding.placement:
        args.extend(["--threads-batch", str(binding.placement["threads"])])
    if not binding.placement["gpuLayers"]:
        args.extend(["--device", "none"])
    if binding.template:
        args.extend(["--chat-template-file", str(binding.template.path)])
    if "reasoningBudget" in settings:
        args.extend(["--reasoning-budget", str(settings["reasoningBudget"])])
    return args


def _request(port: int, key: str, path: str, deadline: float, data: dict | None = None) -> tuple[int, dict]:
    # HTTPConnection opens precisely this IPv4 loopback address with no proxy, redirects, or DNS lookup.
    conn = http.client.HTTPConnection(_HOST, port, timeout=_remaining(deadline))
    try:
        body = json.dumps(data, ensure_ascii=True).encode("utf-8") if data is not None else None
        if body is not None and len(body) > _MAX_HTTP_BYTES:
            raise RuntimeFailure("Inference request exceeds 2 MiB", code="request-too-large")
        conn.request("POST" if body is not None else "GET", path, body, {
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept": "application/json", "Connection": "close",
        })
        with conn.getresponse() as response:
            raw = response.read(_MAX_HTTP_BYTES + 1)
            if len(raw) > _MAX_HTTP_BYTES:
                raise RuntimeFailure("Inference response exceeds 2 MiB", code="response-too-large")
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeError) as exc:
                raise RuntimeFailure("Inference server did not return JSON", code="invalid-response") from exc
            if not isinstance(payload, dict):
                raise RuntimeFailure("Inference server did not return a JSON object", code="invalid-response")
            return response.status, payload
    finally:
        conn.close()


def _await_model(process: subprocess.Popen, port: int, key: str, alias: str, deadline: float) -> float:
    start = time.monotonic()
    while True:
        _remaining(deadline)
        if process.poll() is not None:
            raise RuntimeFailure(f"Native llama-server exited during startup ({process.returncode})", code="startup-failed")
        request_deadline = min(deadline, time.monotonic() + 1)
        try:
            status, health = _request(port, key, "/health", request_deadline)
            if status == 200 and health.get("status") == "ok":
                status, models = _request(port, key, "/v1/models", request_deadline)
                entries = models.get("data")
                model_ids = [entry.get("id") for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []
                if status != 200 or model_ids != [alias] or process.poll() is not None:
                    raise RuntimeFailure("Model handshake did not identify the bound process", code="identity-mismatch")
                return time.monotonic() - start
        except (OSError, http.client.HTTPException):
            pass  # The native process is still opening its socket or loading weights.
        time.sleep(min(0.2, _remaining(deadline)))


def _drain_log(stream, tail: deque) -> None:
    try:
        for chunk in iter(lambda: stream.read1(4096), b""):
            tail.append(chunk)
    except OSError:
        pass


def _response(payload: dict, alias: str) -> tuple[str, dict]:
    choices = payload.get("choices")
    if payload.get("model") != alias or not isinstance(choices, list) or len(choices) != 1:
        raise RuntimeFailure("Completion could not be tied to the bound model", code="identity-mismatch")
    choice = choices[0]
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise RuntimeFailure("Model did not stop with a complete proposal", code="incomplete-output")
    message = choice.get("message")
    if (
        not isinstance(message, dict) or message.get("role") != "assistant"
        or message.get("tool_calls") or message.get("function_call")
    ):
        raise RuntimeFailure("Unexpected tool call or malformed assistant message", code="invalid-response")
    output = message.get("content")
    if not isinstance(output, str) or not output.strip():
        raise RuntimeFailure("Model returned no proposal text", code="empty-output")
    usage = payload.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    return output, {
        key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if type(usage.get(key)) is int and usage[key] >= 0
    }


def _peak_working_set_mib(pid: int) -> int | None:
    if platform.system() == "Linux":
        try:
            for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) // 1024
        except (OSError, ValueError):
            return None
    if os.name == "nt":
        # PROCESS_MEMORY_COUNTERS starts with two DWORDs and eight SIZE_Ts.
        class Counters(ctypes.Structure):
            _fields_ = [
                ("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                ("peak", ctypes.c_size_t), ("other", ctypes.c_size_t * 7),
            ]

        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x1000, False, pid)
        if handle:
            try:
                counters = Counters()
                counters.size = ctypes.sizeof(counters)
                query = ctypes.windll.psapi.GetProcessMemoryInfo
                if query(ctypes.c_void_p(handle), ctypes.byref(counters), counters.size):
                    return counters.peak // (1024 * 1024)
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
    return None


def _run_server(binding: Binding, request: dict, settings: dict, deadline: float, *, lease) -> tuple[str, dict, dict]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((_HOST, 0))
        port = sock.getsockname()[1]
    key = secrets.token_urlsafe(32)
    alias = "agpk-" + secrets.token_hex(16)
    request["model"] = alias
    with tempfile.TemporaryDirectory(prefix="agpk-model-") as temp_name:
        scratch = Path(temp_name)
        key_file = scratch / "api-key"
        with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as stream:
            stream.write(key + "\n")
        tail: deque = deque(maxlen=8)
        process = subprocess.Popen(
            _server_command(binding, port, alias, key_file, settings),
            cwd=scratch, env=_process_env(binding), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        windows_job = None
        try:
            lease.record_process(process.pid)
            if os.name == "nt":
                windows_job = attach_windows_job(process)
        except BaseException:
            process.kill()
            process.wait()
            process.stdout.close()
            raise
        log_thread = threading.Thread(target=_drain_log, args=(process.stdout, tail), daemon=True)
        log_thread.start()
        deadline_reached = threading.Event()

        def expire() -> None:
            deadline_reached.set()
            if process.poll() is None:
                process.kill()

        timer = threading.Timer(max(0, deadline - time.monotonic()), expire)
        timer.start()
        problem = None
        try:
            startup = _await_model(process, port, key, alias, min(deadline, time.monotonic() + binding.placement["startupSeconds"]))
            start_inference = time.monotonic()
            status, response = _request(port, key, "/v1/chat/completions", deadline, data=request)
            if status != 200:
                raise RuntimeFailure(f"Local inference request failed (HTTP {status})", code="inference-failed")
            output, usage = _response(response, alias)
            inference_seconds = round(time.monotonic() - start_inference, 3)
            _remaining(deadline)
            return output, usage, {
                "startupSeconds": round(startup, 3),
                "inferenceSeconds": inference_seconds,
                "peakWorkingSetMiB": _peak_working_set_mib(process.pid),
            }
        except (RuntimeFailure, OSError, http.client.HTTPException) as exc:
            problem = exc if isinstance(exc, RuntimeFailure) else RuntimeFailure("Local llama-server connection failed")
            if deadline_reached.is_set() or isinstance(exc, TimeoutError):
                problem = RuntimeFailure("Local inference exceeded its time limit", code="timeout")
            raise problem from (exc if problem is not exc else None)
        finally:
            timer.cancel()
            try:
                if process.poll() is None:
                    process.kill()
            finally:
                if windows_job is not None:
                    windows_job()
            process.wait(timeout=10)
            log_thread.join(timeout=2)
            process.stdout.close()
            if problem:
                # Caller may inspect diagnostics on this machine. They are never part of portable provenance.
                problem.diagnostics = b"".join(tail).decode("utf-8", errors="replace").replace(key, "[redacted]")[-8192:]


def infer(
    binding: Binding, *, system: str, prompt: str, effort: str, max_tokens: int,
    timeout: float, schema: dict | None = None,
) -> dict:
    """Run one proposal request. This adapter never executes the returned text."""
    if effort not in binding.efforts:
        raise ValueError(f"Profile {binding.profile} has no qualified mapping for effort {effort}")
    if type(timeout) not in (float, int) or not 1 <= timeout <= 3600:
        raise ValueError("Inference timeout must be from 1 to 3600 seconds")
    _integer(max_tokens, 1, binding.placement["contextTokens"] - 1, "max_tokens")
    if not isinstance(system, str) or not isinstance(prompt, str) or not system.strip() or not prompt.strip():
        raise ValueError("Local inference requires nonempty system and user text")
    if schema is not None and not isinstance(schema, dict):
        raise ValueError("The structured output schema must be an object")
    settings = binding.efforts[effort]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    if binding.placement["systemMessage"] == "prepend":
        messages = [{"role": "user", "content": f"{system}\n\n--- Task input ---\n{prompt}"}]
    request = {
        "messages": messages, "stream": False, "max_tokens": max_tokens,
        "temperature": binding.placement["temperature"], "seed": binding.placement["seed"],
    }
    if "reasoningEffort" in settings:
        request["reasoning_effort"] = settings["reasoningEffort"]
    if "chatTemplateKwargs" in settings:
        request["chat_template_kwargs"] = settings["chatTemplateKwargs"]
    if schema is not None:
        request["response_format"] = {"type": "json_object", "schema": schema}
    start = time.monotonic()
    requested_threads = binding.placement.get("threads", min(4, os.cpu_count() or 1))
    binding = replace(binding, placement={**binding.placement, "threads": requested_threads})
    gpu = binding.placement["gpuIndex"] if binding.placement["gpuLayers"] else None
    resources = Resources(ram_mib=max(256, binding.requirements["ramMiB"]), cpu_slots=requested_threads,
                          vram_mib=max(256, binding.requirements["vramMiB"]) if gpu is not None else 0, gpu=gpu)
    provenance = {
        "profile": binding.profile,
        "selectedModel": binding.model,
        "selectedRuntime": binding.runtime_version,
        "effort": {"requested": effort, "applied": settings, "status": "mapped" if settings else "runtime-default"},
        "placement": binding.placement,
        "requirements": binding.requirements,
        "maxTokens": max_tokens,
        "timeoutSeconds": timeout,
        "structuredOutput": schema is not None,
    }
    def artifact_stamps():
        artifacts = (binding.executable, *binding.libraries, *binding.weights)
        if binding.template:
            artifacts += (binding.template,)
        return [(item.path.resolve(strict=True), item.path.stat()) for item in artifacts]

    try:
        stamps = artifact_stamps()
        provenance.update(_verified(binding, start + timeout))
        # Use the exact ordered weight bytes as the host-wide identity, regardless of checkout,
        # profile name, model role, runtime binary or effort settings.
        model_key = "llama-" + hashlib.sha256(
            b"".join(bytes.fromhex(weight.sha256) for weight in binding.weights)
        ).hexdigest()
        with acquire("llama-inference", resources, exclusive_key=model_key) as lease:
            provenance["resourceTicket"] = lease.ticket
            # The queue may outlive the original file check. Compare identity, size and
            # write timestamps while ignoring atime changes from the verification read.
            def signature(entries):
                return [(path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                        for path, stat in entries]

            if (signature(stamps) != signature(artifact_stamps()) or
                    {item.path.name for item in binding.libraries} !=
                    {path.name for path in binding.executable.path.parent.iterdir() if _LIBRARY.fullmatch(path.name)}):
                raise RuntimeFailure("Local artifacts changed while waiting for resources", code="artifact-mismatch")
            provenance["resourcesBeforeStart"] = preflight(binding, check_memory=False)
            output, usage, performance = _run_server(binding, request, settings, time.monotonic() + timeout, lease=lease)
    except (RuntimeFailure, OSError) as exc:
        failure = exc if isinstance(exc, RuntimeFailure) else RuntimeFailure("Could not start or read the local runtime")
        failure.provenance = {
            **provenance, "status": failure.code, "durationSeconds": round(time.monotonic() - start, 3),
        }
        raise failure from (exc if failure is not exc else None)
    return {"output": output, "provenance": {
        **provenance, "status": "completed", "durationSeconds": round(time.monotonic() - start, 3),
        **performance, "usage": usage,
    }}
