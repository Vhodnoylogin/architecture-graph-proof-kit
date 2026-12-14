"""Run the bounded deployment checks and retain TLC output for each configuration."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


CHECKS = {
    "safe": None,
    "two-genesis": "OneGenesis",
    "no-reservation-lease": "OneGenesis",
    "moving-main": "CreationFromMain",
    "wrong-reserved-git": "InitialGitMatchesReservation",
    "no-first-lease": "RetainsAcceptedUpdates",
    "git-first": "RecoverableHistory",
    "no-lease": "CompareAndSwap",
    "unknown-success": "HonestReceipt",
    "ack-tip-only": "HonestConflict",
    "ack-pin-only": "HonestReceipt",
    "ack-without-exact-pin": "ExactAcknowledgement",
    "attach-tip": "ExactAttachment",
    "attach-main": "ExactAttachment",
    "empty-on-error": "ExactAttachment",
    "witness-pending-upload": "NoPendingUploadRestoreWitness",
    "witness-foreign-pin": "NoForeignPinRefusalWitness",
    "witness-concurrent-writers": "NoConcurrentWriterRejectionWitness",
    "witness-old-snapshot": "NoLostReplyRecoveryWitness",
    "witness-advanced-head": "NoAdvancedHeadRecoveryWitness",
    "witness-selected-main": "NoSelectedMainWitness",
    "worker-safe": None,
    "worker-repeated-submit": "DuplicateDoesNotClaim",
    "worker-status-denied": "StatusReachable",
    "worker-circular-submit": "SubmissionReachable",
    "worker-intent-needs-admission": "SubmissionReachable",
    "worker-double-claim": "SingleClaim",
    "worker-lost-receipt": "SealedSuccess",
    "worker-stale-retry": "NoStaleRestart",
    "worker-partial-restore": "NoPartialRestoredRetry",
    "worker-restored-witness": "NoRestoredWitness",
    "worker-retry-witness": "NoRetriedWitness",
}


def run(check, jar, log_dir):
    name, violation = check
    model = "AsyncWorker.tla" if name.startswith("worker-") else "ProjectDeployment.tla"
    root = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="project-deployment-tlc-") as metadata:
        result = subprocess.run(
            [
                "java", "-XX:+UseParallelGC", "-Xmx384m", f"-Djava.io.tmpdir={metadata}", "-cp", str(jar),
                "tlc2.TLC", "-workers", "1", "-metadir", metadata,
                "-config", f"{name}.cfg", model,
            ],
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    output = result.stdout
    (log_dir / f"{name}.log").write_text(output, encoding="utf-8")
    if violation is None:
        expected = result.returncode == 0 and "Model checking completed. No error has been found." in output
        detail = next((line for line in reversed(output.splitlines()) if "distinct states found" in line), "")
    else:
        expected = result.returncode != 0 and (
            f"Invariant {violation} is violated." in output
            or f"Invariant {violation} is violated by the initial state:" in output)
        detail = f"{violation} violation"
    return expected, f'{name}: {"OK" if expected else "FAILED"} ({detail})'


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python run-tlc.py <path-to-tla2tools.jar> <log-directory>")
    jar = Path(sys.argv[1]).resolve(strict=True)
    log_dir = Path(sys.argv[2]).resolve()
    log_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda check: run(check, jar, log_dir), CHECKS.items()))
    for _, summary in results:
        print(summary)
    return 0 if all(passed for passed, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
