"""Finite media jobs, interruption recovery and evidence-linked knowledge drafts.

Tags: медиа, инструменты

create --spec local/spec.json; run JOB; status JOB; draft JOB --text-file local/conclusion.txt
Kinds: inspect, audio, frames, sample, speak, transcribe, speech-info.
spec: kind, input/source/textFile, seconds (<=300), frames (<=12), language,
engine (windows|piper|whisper), model, voice. Artifacts stay in local/media-jobs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
import sys
import uuid

import external
from paths import P
sys.path.insert(0, str(P.deploy_tools))
from storage_io import atomic_write
from save_lock import SaveLock
from timestamps import now

KINDS = {"inspect", "audio", "frames", "sample", "speak", "transcribe", "speech-info"}
ALLOWED = {"kind", "input", "source", "textFile", "seconds", "frames", "language", "engine", "model", "voice"}


def digest(path):
    if not path.is_file() or path.stat().st_size > 2 * 1024**3:
        raise ValueError("input must be an existing file up to 2 GiB")
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate(spec, root):
    if not isinstance(spec, dict) or set(spec) - ALLOWED or spec.get("kind") not in KINDS:
        raise ValueError("unknown job parameters or kind")
    spec = dict(spec)
    kind = spec["kind"]
    seconds = spec.get("seconds", 30)
    if type(seconds) not in (float, int) or not math.isfinite(seconds) or not 0 < seconds <= 300:
        raise ValueError("seconds: greater than 0 and at most 300")
    spec["seconds"] = seconds
    count = spec.get("frames", 4)
    if type(count) is not int or not 1 <= count <= 12:
        raise ValueError("frames: from 1 to 12")
    spec["frames"] = count
    needed = {"input"} if kind in ("inspect", "audio", "frames", "transcribe") else {"textFile"} if kind == "speak" else set()
    if kind == "sample" and (not isinstance(spec.get("source"), str) or not spec["source"]):
        raise ValueError("sample requires an explicit source")
    engine = spec.get("engine", "windows")
    if kind in ("speak", "transcribe", "speech-info"):
        choices = ("windows", "piper") if kind == "speak" else ("windows", "whisper") if kind == "transcribe" else ("windows",)
        if engine not in choices:
            raise ValueError("engine is incompatible with the job kind")
        spec["engine"] = engine
        if engine != "windows":
            needed.add("model")
        if kind == "transcribe" and not spec.get("language"):
            raise ValueError("language of the installed recognizer/model is required")
    for key in needed:
        if not isinstance(spec.get(key), str) or not spec[key]:
            raise ValueError("required field: " + key)
    sources = {}
    if kind == "sample" and (root / spec["source"]).is_file():
        path = (root / spec["source"]).resolve()
        spec["source"] = str(path)
        sources["source"] = {"path": str(path), "sha256": digest(path)}
    for key in ("input", "model", "textFile"):
        if key in spec:
            path = (root / spec[key]).resolve()
            sources[key] = {"path": str(path), "sha256": digest(path)}
            spec[key] = str(path)
    if "textFile" in sources and Path(spec["textFile"]).stat().st_size > 64 * 1024:
        raise ValueError("speech synthesis text must be at most 64 KiB")
    return spec, sources


class Jobs:
    def __init__(self, local, root, machine=None):
        self.local, self.root, self.machine = Path(local), Path(root), machine
        self.base = self.local / "media-jobs"

    def folder(self, job_id):
        if str(uuid.UUID(job_id)) != job_id:
            raise ValueError("a job UUID is required")
        return self.base / job_id

    def load(self, job_id):
        return json.loads((self.folder(job_id) / "job.json").read_text(encoding="utf-8"))

    def store(self, job):
        atomic_write(self.folder(job["id"]) / "job.json", json.dumps(job, ensure_ascii=False, indent=2) + "\n")

    def create(self, spec):
        spec, sources = validate(spec, self.root)
        job = {"version": 1, "id": str(uuid.uuid4()), "createdAt": now(), "status": "pending", "spec": spec,
               "sources": sources, "steps": {}, "attempts": 0}
        self.store(job)
        return job

    def run(self, job_id):
        folder = self.folder(job_id)
        with SaveLock(folder / "job.lock"):
            job = self.load(job_id)
            if job.get("invalidInputs"):
                raise ValueError("input changed during processing; create a new job")
            for source in job["sources"].values():
                if digest(Path(source["path"])) != source["sha256"]:
                    raise ValueError("input changed; create a new job")
            if job["status"] == "ok":
                for result in job["steps"].values():
                    for artifact in result["artifacts"]:
                        if digest(Path(artifact["path"])) != artifact["sha256"]:
                            raise ValueError("completed artifact changed; create a new job")
                return job
            # Reserve a new attempt durably, and preserve interrupted/legacy folders.
            reserved = [int(m[1]) for path in folder.iterdir()
                        if (m := re.fullmatch(r'attempt-(\d+)', path.name))]
            job['attempts'] = max([job['attempts'], *reserved]) + 1
            attempt = folder / ("attempt-%d" % job["attempts"])
            job.update(status='preparing', startedAt=now(), currentAttempt=attempt.name)
            self.store(job)
            attempt.mkdir()
            spec, kind = job["spec"], job["spec"]["kind"]
            job.update(status="running", startedAt=now())
            self.store(job)

            def step(name, profile, params):
                previous = job["steps"].get(name)
                if previous and previous["status"] == "ok":
                    for artifact in previous["artifacts"]:
                        if digest(Path(artifact["path"])) != artifact["sha256"]:
                            raise ValueError("completed artifact changed; create a new job")
                    return previous
                result, run_folder = external.execute(name, profile, params, self.root, self.local, self.machine)
                result["run"] = str(run_folder / "result.json")
                if name == "inspect" and result["status"] == "ok":
                    stdout = run_folder / "stdout.txt"
                    result["artifacts"].append({"path": str(stdout), "bytes": stdout.stat().st_size})
                for artifact in result["artifacts"]:
                    artifact["sha256"] = digest(Path(artifact["path"]))
                job["steps"][name] = result
                self.store(job)
                if result["status"] != "ok":
                    raise RuntimeError("step did not complete: " + name + "; " + result["run"])
                return result

            def ffmpeg(name, argv, output):
                return step(name, {"executable": "ffmpeg", "argv": ["-nostdin", "-n"] + argv + ["-fs", "67108864", "{output}"],
                                   "outputs": ["output"], "timeout": 360}, {"output": str(output)})

            def speech(action, output, extra):
                request = attempt / (action + "-request.json")
                atomic_write(request, json.dumps({"action": action, **extra}, ensure_ascii=False))
                script = Path(__file__).with_name("windows-speech.ps1")
                return step(action, {"executable": "powershell.exe", "argv": ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script),
                    "-Request", "{request}", "-Output", "{output}"], "inputs": ["request"], "outputs": ["output"], "timeout": 360},
                    {"request": str(request), "output": str(output)})

            try:
                seconds = str(spec["seconds"])
                if kind == "inspect":
                    result = step("inspect", external.profiles()["media-info"], {"input": spec["input"]})
                    # stdout is an artifact too; its JSON remains available for later processing.
                    metadata = json.loads(Path(result["run"]).with_name("stdout.txt").read_text(encoding="utf-8"))
                    atomic_write(folder / "metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
                elif kind in ("audio", "transcribe"):
                    result = ffmpeg("audio", ["-i", spec["input"], "-t", seconds, "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le"], attempt / "audio.wav")
                    audio = result["artifacts"][0]["path"]
                    if kind == "transcribe":
                        if spec["engine"] == "windows":
                            speech("transcribe", attempt / "transcript.json", {"input": audio, "language": spec["language"]})
                        else:
                            step("transcribe", {"executable": "whisper-cli", "argv": ["-m", "{model}", "-f", "{input}", "-l", "{language}", "-oj", "-of", "{prefix}"],
                                "inputs": ["model", "input"], "outputs": ["output"], "outputBindings": {"output": {"parameter": "prefix", "suffix": ".json"}}, "timeout": 900},
                                {"model": spec["model"], "input": audio, "language": spec["language"], "prefix": str(attempt / "transcript"), "output": str(attempt / "transcript.json")})
                elif kind == "frames":
                    for i in range(spec["frames"]):
                        at = spec["seconds"] * i / spec["frames"]
                        ffmpeg("frame-%d" % i, ["-ss", str(at), "-i", spec["input"], "-frames:v", "1"], attempt / ("frame-%d.png" % i))
                elif kind == "sample":
                    ffmpeg("sample", ["-i", spec["source"], "-t", seconds, "-c", "copy"], attempt / "sample.mkv")
                elif kind == "speech-info":
                    speech("info", attempt / "engines.json", {})
                elif kind == "speak":
                    if spec["engine"] == "windows":
                        speech("speak", attempt / "speech.wav", {k: spec[k] for k in ("textFile", "voice", "language") if k in spec})
                    else:
                        profile = external.profiles()["speech-synthesize"]
                        step("speak", profile, {"text": Path(spec["textFile"]).read_text(encoding="utf-8-sig"), "model": spec["model"], "output": str(attempt / "speech.wav")})
                for source in job["sources"].values():
                    if digest(Path(source["path"])) != source["sha256"]:
                        job["invalidInputs"] = True
                        raise ValueError("input changed during processing; create a new job")
                job.pop("error", None)
                job.update(status="ok", finishedAt=now())
            except (OSError, ValueError, RuntimeError) as exc:
                job.update(status="error", finishedAt=now(), error=str(exc))
            self.store(job)
            return job

    def draft(self, job_id, conclusion):
        job = self.load(job_id)
        if job["status"] != "ok":
            raise ValueError("a draft requires a successful job")
        for source in job["sources"].values():
            if digest(Path(source["path"])) != source["sha256"]:
                raise ValueError("source changed after processing")
        lines = ["# Media knowledge draft", "", "Tags: медиа, сущность", "", "Status: requires human/AI verification; recognition does not prove a fact.",
                 "", "Job: `%s`; completed: %s." % (job_id, job["finishedAt"]), "", "## Conclusion", "", conclusion, "", "## Evidence", ""]
        for source in job["sources"].values():
            lines.append("- Source: `%s`; SHA-256 `%s`." % (source["path"], source["sha256"]))
        for name, result in job["steps"].items():
            for artifact in result["artifacts"]:
                if digest(Path(artifact["path"])) != artifact["sha256"]:
                    raise ValueError("artifact changed after processing")
                lines.append("- %s: `%s`; SHA-256 `%s`." % (name, artifact["path"], artifact["sha256"]))
        lines += ["", "When promoting to knowledge, include a source accessible to the recipient and timestamps; local is not synchronized.", ""]
        path = self.folder(job_id) / "knowledge-draft.md"
        atomic_write(path, "\n".join(lines))
        return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    create = sub.add_parser("create")
    create.add_argument("--spec", required=True, type=Path)
    for action in ("run", "status", "draft"):
        parser = sub.add_parser(action)
        parser.add_argument("job")
        if action == "draft":
            parser.add_argument("--text-file", required=True, type=Path)
    args = ap.parse_args()
    try:
        jobs = Jobs(P.local, P.project)
        if args.action == "create":
            result = jobs.create(json.loads(args.spec.read_text(encoding="utf-8-sig")))
        elif args.action == "run":
            result = jobs.run(args.job)
        elif args.action == "status":
            result = jobs.load(args.job)
        else:
            result = {"draft": str(jobs.draft(args.job, args.text_file.read_text(encoding="utf-8-sig")))}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result.get("status") == "error")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
