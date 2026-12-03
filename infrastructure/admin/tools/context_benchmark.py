"""Compare actual task usage, including child sessions and quality evidence.

Tags: токены, субагенты
python context_benchmark.py compare baseline.json candidate.json --output ../local/comparison.json
Version 2 manifests verify taskFiles/conditionFiles hashes, criteriaFile and qualityFile checks,
plus usagePolicy (provider, environment, cachePolicy). Legacy manifests remain readable but cannot
establish comparable savings. No model requests or client setting changes are made.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "infrastructure/deploy/tools"))
from storage_io import atomic_write


def file_inventory(path, entries):
    if not isinstance(entries, list) or not entries:
        raise ValueError('evaluation inputs must be a nonempty file inventory')
    rows, ids = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'id','path','sha256'} or not isinstance(entry['id'], str) or not entry['id'] or entry['id'] in ids:
            raise ValueError('evaluation input IDs must be distinct nonempty strings')
        ids.add(entry['id'])
        actual = hashlib.sha256((path.parent / entry['path']).read_bytes()).hexdigest()
        if actual != entry['sha256']:
            raise ValueError('evaluation input hash mismatch: ' + entry['id'])
        rows.append({'id':entry['id'],'sha256':actual})
    return sorted(rows, key=lambda item:item['id'])


def inventory_digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',',':')).encode()).hexdigest()


def run_identity(path, doc):
    sessions = sorted([{'role':s['role'],'sha256':hashlib.sha256((path.parent/s['metrics']).read_bytes()).hexdigest()}
                       for s in doc['sessions']],key=lambda s:(s['role'],s['sha256']))
    return inventory_digest([{'id':'condition','sha256':inventory_digest(file_inventory(path,doc['conditionFiles']))},
                             {'id':'results','sha256':inventory_digest(file_inventory(path,doc['resultFiles']))},
                             {'id':'metrics','sha256':hashlib.sha256(json.dumps(sessions,sort_keys=True,separators=(',',':')).encode()).hexdigest()}])


def verified_protocol(path, doc, problems):
    """Verify recorded artifacts, not the trustworthiness of their author or checker."""
    if doc.get('version') != 2:
        problems.append('legacy manifest: verified inputs and evaluation protocol are missing')
        return {}
    inputs = file_inventory(path, doc.get('taskFiles'))
    if inventory_digest(inputs) != doc['datasetSha256']:
        raise ValueError('datasetSha256 differs from verified task files')
    condition = file_inventory(path, doc.get('conditionFiles'))
    results = file_inventory(path, doc.get('resultFiles'))
    criteria = hashlib.sha256((path.parent / doc['criteriaFile']).read_bytes()).hexdigest()
    quality = json.loads((path.parent / doc['qualityFile']).read_text(encoding='utf-8-sig'))
    if quality.get('version') != 1 or quality.get('task') != doc['task'] or quality.get('datasetSha256') != doc['datasetSha256'] or quality.get('criteriaSha256') != criteria:
        raise ValueError('quality evidence does not identify the same task, inputs and criteria')
    checks = quality.get('checks')
    if not isinstance(checks, list) or not checks or any(not isinstance(c, dict) or not isinstance(c.get('id'), str) or not c['id'] or not isinstance(c.get('evidence'), str) or not c['evidence'].strip() for c in checks):
        raise ValueError('quality checks require IDs and evidence')
    if len({c['id'] for c in checks}) != len(checks):
        raise ValueError('duplicate quality check ID')
    if any(c.get('passed') is not True for c in checks): problems.append('quality check failed')
    checker = quality.get('checker')
    policy = doc.get('usagePolicy')
    if not isinstance(checker, str) or not checker or not isinstance(policy, dict) or set(policy) != {'provider','environment','cachePolicy'} or any(not isinstance(v,str) or not v.strip() for v in policy.values()):
        raise ValueError('checker and provider/environment/cache policy must be explicit')
    return {'inputs':inputs,'conditionFiles':condition,'resultFiles':results,'criteriaSha256':criteria,'checker':checker,
            'checkIds':sorted(c['id'] for c in checks),'usagePolicy':policy,'qualityRunSha256':quality.get('runSha256')}


def load_run(path):
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(doc.get("task"), str) or not doc["task"]:
        raise ValueError("A fixed task name is required")
    if not re.fullmatch(r"[0-9a-f]{64}", doc.get("datasetSha256", "")):
        raise ValueError("Input dataset SHA-256 is required")
    if not isinstance(doc.get("models"), list) or not doc["models"] or not isinstance(doc.get("efforts"), list) or not doc["efforts"]:
        raise ValueError("models and efforts are required")
    sessions, ids, tokens, problems = doc.get("sessions", []), set(), 0, []
    protocol = verified_protocol(path, doc, problems)
    observed_models, observed_efforts = set(), set()
    configurations, root_settings, root_id, child_ids = set(), set(), None, set()
    if not isinstance(sessions, list) or not sessions or not any(s.get("role") == "root" for s in sessions):
        raise ValueError("A root session is required; list child sessions separately")
    for session in sessions:
        if session.get("role") not in ("root", "child"):
            raise ValueError("Session role must be root or child")
        metric_path = (path.parent / session["metrics"]).resolve()
        metrics = json.loads(metric_path.read_text(encoding="utf-8-sig"))
        if protocol and metrics.get('provider') != protocol['usagePolicy']['provider']:
            problems.append('metric provider differs from evaluation policy')
        if protocol:
            source=metrics.get('source',{})
            environment=source.get('environment') or source.get('cliVersion')
            if environment != protocol['usagePolicy']['environment']:
                problems.append('observed client environment differs or is unknown')
            cached=(metrics.get('usage') or {}).get('cached_input_tokens')
            if protocol['usagePolicy']['cachePolicy'] != 'fresh-session' or type(cached) is not int or cached != 0:
                problems.append('controlled cold-cache comparison requires observed zero cached input tokens')
        identity = (metrics.get("provider"), metrics.get("source", {}).get("sessionId"), metrics.get("source", {}).get("turnId"))
        if not all(identity[:2]) or identity in ids or any(i[:2] == identity[:2] and (i[2] is None or identity[2] is None) for i in ids):
            raise ValueError("Session identity is missing or counted twice")
        ids.add(identity)
        if session["role"] == "root":
            if root_id and root_id != identity[:2]:
                raise ValueError("Exactly one root session is required; its turns may have separate metrics")
            root_id = identity[:2]
        else:
            child_ids.add(identity[:2])
        if metrics.get("version") != 1 or metrics.get("complete") is not True:
            problems.append("Incomplete metrics: " + session["metrics"])
        observed_models.update(metrics.get("models", []))
        observed_efforts.update(metrics.get("efforts", []))
        settings = (tuple(sorted(metrics.get("models", []))), tuple(sorted(metrics.get("efforts", []))))
        if len(settings[0]) != 1 or len(settings[1]) != 1:
            problems.append("Metric contains model/effort changes; record separate turns")
        configurations.add(settings)
        if session["role"] == "root":
            root_settings.add(settings)
        n = (metrics.get("usage") or {}).get("total_tokens")
        if type(n) is not int or n < 0:
            problems.append("Session usage is unknown")
        else:
            tokens += n
    if doc.get("coverageComplete") is not True:
        problems.append("Child-session and retry coverage is not confirmed")
    if doc.get("qualityPassed") is not True or not isinstance(doc.get("qualityEvidence"), str) or not doc["qualityEvidence"].strip():
        problems.append("Equivalent result quality is not confirmed")
    if observed_models != set(doc["models"]) or observed_efforts != set(doc["efforts"]):
        problems.append("Session settings differ from the manifest")
    if root_id in child_ids:
        raise ValueError("Root session is also labelled as a child")
    if protocol:
        actual_identity=run_identity(path,doc)
        if protocol['qualityRunSha256'] != actual_identity:
            problems.append('quality evidence belongs to another condition, result or session metrics')
        protocol['runSha256']=actual_identity
    elapsed = doc.get("elapsedSeconds")
    if type(elapsed) not in (int, float) or not 0 <= elapsed < float("inf"):
        raise ValueError("Finite elapsedSeconds >= 0 is required")
    contexts = []
    for name in doc.get("contextFiles", []):
        raw = (path.parent / name).read_bytes()
        contexts.append({"path": name, "sha256": hashlib.sha256(raw).hexdigest(), "characters": len(raw.decode("utf-8-sig")), "bytes": len(raw)})
    return {"task": doc["task"], "datasetSha256": doc["datasetSha256"], "models": sorted(doc["models"]),
            "protocol": protocol,
            "efforts": sorted(doc["efforts"]), "totalTokens": tokens if not problems else None,
            "configurations": sorted(configurations), "rootSettings": sorted(root_settings),
            "sessions": len(sessions), "elapsedSeconds": elapsed, "contexts": contexts, "problems": problems}


def compare(baseline, candidate):
    try:
        a, b = load_run(baseline), load_run(candidate)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return {'version':2,'comparable':False,'problems':['invalid evaluation evidence: '+str(error)],
                'tokenSavingsPercent':None,'elapsedDifferenceSeconds':None}
    problems = ["baseline: " + x for x in a["problems"]] + ["candidate: " + x for x in b["problems"]]
    for key in ("task", "datasetSha256", "models", "efforts", "configurations", "rootSettings"):
        if a[key] != b[key]:
            problems.append("Incomparable " + key)
    for key in ('criteriaSha256','checker','checkIds','usagePolicy'):
        if a['protocol'].get(key) != b['protocol'].get(key):
            problems.append('incomparable evaluation protocol: ' + key)
    if not a["totalTokens"]:
        problems.append("No positive baseline usage")
    valid = not problems
    return {"version": 1, "comparable": valid, "baseline": a, "candidate": b, "problems": problems,
            "tokenSavingsPercent": round(100 * (a["totalTokens"] - b["totalTokens"]) / a["totalTokens"], 3) if valid else None,
            "elapsedDifferenceSeconds": b["elapsedSeconds"] - a["elapsedSeconds"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("compare",))
    ap.add_argument("baseline", type=Path)
    ap.add_argument("candidate", type=Path)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    try:
        from paths import P
        target = args.output.resolve()
        if not target.is_relative_to(P.local.resolve()) or target.exists():
            raise ValueError("New result must be stored in local")
        result = compare(args.baseline, args.candidate)
        atomic_write(target, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print("Comparison: " + str(target) + "; comparable: " + str(result["comparable"]))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
