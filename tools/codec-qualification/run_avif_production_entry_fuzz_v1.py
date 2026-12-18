#!/usr/bin/env python3
"""Execute or scaffold AVIF production-entry malformed-input qualification.

This qualification-only producer validates the content-addressed fuzz corpus,
optionally runs each payload through a reviewed native executor under sanitizer
observation, and emits a path-free security report. It does not claim promotion
evidence, satisfy the registry security bridge, or substitute for retained
content-addressed regressions after real sanitizer findings.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

import codec_v2 as common

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fuzz_avif_production_entry as fuzz  # noqa: E402


REPORT_ID = "bgd-avif-production-entry-security-report-v1"
REPORT_HASH_CONTRACT = common.CANONICAL_HASH_CONTRACT
REQUIRED_SANITIZERS = ("address", "undefined", "leak")
EXECUTOR_ENV_MARKERS = {
    "address": ("ASAN_OPTIONS", "LSAN_OPTIONS"),
    "undefined": ("UBSAN_OPTIONS",),
    "leak": ("LSAN_OPTIONS",),
}
DEFAULT_TIMEOUT_MS = 5_000
MAX_TIMEOUT_MS = 60_000
ZERO_SHA256 = "0" * 64

REPORT_FIELDS = {
    "schema_version",
    "report_id",
    "self_hash_contract",
    "report_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "entrypoint",
    "corpus_id",
    "corpus_sha256",
    "index_sha256",
    "execution_mode",
    "sanitizer_requirements",
    "sanitizer_observed",
    "executor_sha256",
    "case_results",
    "retained_regressions",
    "limitations",
}
CASE_RESULT_FIELDS = {
    "case_id",
    "input_sha256",
    "expected_stage",
    "expected_kind",
    "outcome",
    "exit_code",
    "duration_ms",
    "stderr_sha256",
}


def _report_sha256(report: dict[str, Any]) -> str:
    return common.self_digest(REPORT_ID, report, "report_sha256")


def _observed_sanitizers() -> list[str]:
    observed: list[str] = []
    for name, markers in EXECUTOR_ENV_MARKERS.items():
        if any(os.environ.get(marker) for marker in markers):
            observed.append(name)
    return observed


def _require_sanitizers_present() -> list[str]:
    observed = _observed_sanitizers()
    missing = [name for name in REQUIRED_SANITIZERS if name not in observed]
    if missing:
        raise common.CodecV2Error(
            "sanitizer environment is incomplete for production-entry fuzz execution: "
            + ", ".join(missing)
        )
    return observed


def _load_corpus(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest_path = root / "manifest.json"
    index_path = root / "index.json"
    manifest = fuzz.decode_corpus_manifest(manifest_path.read_bytes(), root=root)
    index = fuzz.decode_index(index_path.read_bytes())
    if manifest["index_sha256"] != index["index_sha256"]:
        raise common.CodecV2Error("corpus manifest and index hash mismatch")
    return manifest, index


def _executor_digest(executor: Path) -> str:
    payload = executor.read_bytes()
    if len(payload) == 0:
        raise common.CodecV2Error("executor must be a nonempty regular file")
    if not os.access(executor, os.X_OK):
        raise common.CodecV2Error("executor must be executable")
    return hashlib.sha256(payload).hexdigest()


def _run_case(
    executor: Path,
    payload_path: Path,
    *,
    timeout_ms: int,
) -> tuple[int, int, str]:
    start = time.monotonic()
    try:
        completed = subprocess.run(
            [str(executor), str(payload_path)],
            capture_output=True,
            check=False,
            timeout=timeout_ms / 1000.0,
        )
    except subprocess.TimeoutExpired:
        elapsed_ms = int((time.monotonic() - start) * 1000)
        return 124, elapsed_ms, "executor timed out"
    elapsed_ms = int((time.monotonic() - start) * 1000)
    stderr = completed.stderr.decode("utf-8", errors="replace")
    return completed.returncode, elapsed_ms, stderr


def _case_outcome(exit_code: int, stderr: str) -> str:
    if exit_code == 124:
        return "timeout"
    lowered = stderr.lower()
    if "sanitizer" in lowered or "asan:" in lowered or "ubsan:" in lowered:
        return "sanitizer-abort"
    if exit_code == 0:
        return "handled-rejection"
    if exit_code in {1, 2}:
        return "worker-error"
    return "unexpected-exit"


def build_dry_run_report(corpus_root: Path) -> dict[str, Any]:
    manifest, index = _load_corpus(corpus_root)
    case_results: list[dict[str, Any]] = []
    for case in manifest["cases"]:
        case_results.append(
            {
                "case_id": case["case_id"],
                "input_sha256": case["input_sha256"],
                "expected_stage": case["expected_stage"],
                "expected_kind": case["expected_kind"],
                "outcome": "not-executed",
                "exit_code": None,
                "duration_ms": None,
                "stderr_sha256": ZERO_SHA256,
            }
        )
    report_base = _report_base(
        manifest=manifest,
        index=index,
        execution_mode="dry-run",
        sanitizer_observed=[],
        executor_sha256=ZERO_SHA256,
        case_results=case_results,
        retained_regressions=[],
        limitations=[
            "Dry-run report records corpus binding only; no native executor ran.",
            "Sanitizer-backed execution against bg-pipeline-decode-before-allocation remains outstanding.",
            "Retained content-addressed regressions require a separate reviewed producer after real findings.",
            "This report cannot satisfy the registry fuzz-security-payload bridge.",
        ],
    )
    return {**report_base, "report_sha256": _report_sha256(report_base)}


def execute_corpus(
    corpus_root: Path,
    executor: Path,
    *,
    timeout_ms: int,
    require_sanitizers: bool,
) -> dict[str, Any]:
    manifest, index = _load_corpus(corpus_root)
    sanitizer_observed = _require_sanitizers_present() if require_sanitizers else _observed_sanitizers()
    executor_sha256 = _executor_digest(executor)
    case_results: list[dict[str, Any]] = []
    retained: list[str] = []
    for case in manifest["cases"]:
        payload_path = corpus_root / case["relative_path"]
        exit_code, duration_ms, stderr = _run_case(
            executor,
            payload_path,
            timeout_ms=timeout_ms,
        )
        stderr_digest = hashlib.sha256(stderr.encode("utf-8")).hexdigest()
        outcome = _case_outcome(exit_code, stderr)
        if outcome in {"sanitizer-abort", "timeout", "unexpected-exit"}:
            retained.append(case["input_sha256"])
        case_results.append(
            {
                "case_id": case["case_id"],
                "input_sha256": case["input_sha256"],
                "expected_stage": case["expected_stage"],
                "expected_kind": case["expected_kind"],
                "outcome": outcome,
                "exit_code": exit_code,
                "duration_ms": duration_ms,
                "stderr_sha256": stderr_digest,
            }
        )
    report_base = _report_base(
        manifest=manifest,
        index=index,
        execution_mode="native-executor",
        sanitizer_observed=sanitizer_observed,
        executor_sha256=executor_sha256,
        case_results=case_results,
        retained_regressions=sorted(set(retained)),
        limitations=[
            "Executor protocol is qualification-only and not the production decode entry point.",
            "Only exit codes and stderr digests are recorded; typed rejection kinds are not inferred here.",
            "Retained regression hashes identify unexpected outcomes only; separate review is required.",
            "This report cannot satisfy the registry fuzz-security-payload bridge.",
        ],
    )
    return {**report_base, "report_sha256": _report_sha256(report_base)}


def _report_base(
    *,
    manifest: dict[str, Any],
    index: dict[str, Any],
    execution_mode: str,
    sanitizer_observed: list[str],
    executor_sha256: str,
    case_results: list[dict[str, Any]],
    retained_regressions: list[str],
    limitations: list[str],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "report_id": REPORT_ID,
        "self_hash_contract": REPORT_HASH_CONTRACT,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "entrypoint": index["entrypoint"],
        "corpus_id": manifest["corpus_id"],
        "corpus_sha256": manifest["corpus_sha256"],
        "index_sha256": manifest["index_sha256"],
        "execution_mode": execution_mode,
        "sanitizer_requirements": list(REQUIRED_SANITIZERS),
        "sanitizer_observed": sanitizer_observed,
        "executor_sha256": executor_sha256,
        "case_results": case_results,
        "retained_regressions": retained_regressions,
        "limitations": limitations,
    }


def decode_report(data: bytes, *, corpus_root: Path | None = None) -> dict[str, Any]:
    report = common.exact_object(
        common.decode_json(data, "AVIF production-entry security report"),
        REPORT_FIELDS,
        "report",
    )
    if report["schema_version"] != 1 or report["report_id"] != REPORT_ID:
        raise common.CodecV2Error("AVIF production-entry security report identity/version is unsupported")
    if report["self_hash_contract"] != REPORT_HASH_CONTRACT:
        raise common.CodecV2Error("AVIF production-entry security report hash contract is unsupported")
    if report["qualification_only"] is not True:
        raise common.CodecV2Error("AVIF production-entry security report must remain qualification-only")
    if report["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("AVIF production-entry security report cannot be promotion evidence")
    if report["entrypoint"] != "bg-pipeline-decode-before-allocation":
        raise common.CodecV2Error("AVIF production-entry security report entrypoint is unsupported")
    if report["corpus_id"] != fuzz.CORPUS_ID:
        raise common.CodecV2Error("AVIF production-entry security report corpus binding is unsupported")
    common.digest(report["corpus_sha256"], "report.corpus_sha256")
    common.digest(report["index_sha256"], "report.index_sha256")
    common.digest(report["executor_sha256"], "report.executor_sha256")
    if report["sanitizer_requirements"] != list(REQUIRED_SANITIZERS):
        raise common.CodecV2Error("AVIF production-entry security report sanitizer requirements drift")
    execution_mode = report["execution_mode"]
    if execution_mode not in {"dry-run", "native-executor"}:
        raise common.CodecV2Error("AVIF production-entry security report execution mode is unsupported")
    observed = report["sanitizer_observed"]
    if not isinstance(observed, list):
        raise common.CodecV2Error("AVIF production-entry security report sanitizer observation is invalid")
    for offset, name in enumerate(observed):
        if name not in REQUIRED_SANITIZERS:
            raise common.CodecV2Error(
                f"report.sanitizer_observed[{offset}] names an unsupported sanitizer"
            )
    case_results = report["case_results"]
    if not isinstance(case_results, list) or len(case_results) != len(fuzz.MALFORMED_CASES):
        raise common.CodecV2Error("AVIF production-entry security report case count drift")
    for offset, case in enumerate(case_results):
        normalized = common.exact_object(case, CASE_RESULT_FIELDS, f"report.case_results[{offset}]")
        common.identifier(normalized["case_id"], f"report.case_results[{offset}].case_id")
        common.digest(normalized["input_sha256"], f"report.case_results[{offset}].input_sha256")
        common.digest(normalized["stderr_sha256"], f"report.case_results[{offset}].stderr_sha256")
        outcome = normalized["outcome"]
        if outcome not in {
            "not-executed",
            "handled-rejection",
            "worker-error",
            "sanitizer-abort",
            "timeout",
            "unexpected-exit",
        }:
            raise common.CodecV2Error(f"report.case_results[{offset}].outcome is unsupported")
        if execution_mode == "dry-run":
            if outcome != "not-executed" or normalized["exit_code"] is not None:
                raise common.CodecV2Error("dry-run report must not record native execution facts")
        else:
            if normalized["exit_code"] is None or normalized["duration_ms"] is None:
                raise common.CodecV2Error("native execution report must record exit and duration facts")
            common.integer(
                normalized["duration_ms"],
                f"report.case_results[{offset}].duration_ms",
                0,
                MAX_TIMEOUT_MS,
            )
    retained = report["retained_regressions"]
    if not isinstance(retained, list):
        raise common.CodecV2Error("AVIF production-entry security report retained regressions are invalid")
    for offset, digest in enumerate(retained):
        common.digest(digest, f"report.retained_regressions[{offset}]")
    limitations = report["limitations"]
    if not isinstance(limitations, list) or not limitations:
        raise common.CodecV2Error("AVIF production-entry security report must record limitations")
    if corpus_root is not None:
        manifest, index = _load_corpus(corpus_root)
        if report["corpus_sha256"] != manifest["corpus_sha256"]:
            raise common.CodecV2Error("AVIF production-entry security report corpus hash mismatch")
        if report["index_sha256"] != index["index_sha256"]:
            raise common.CodecV2Error("AVIF production-entry security report index hash mismatch")
    if report["report_sha256"] != _report_sha256(report):
        raise common.CodecV2Error("AVIF production-entry security report self-hash mismatch")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="validated fuzz corpus directory")
    parser.add_argument("--dry-run", action="store_true", help="emit a not-executed security report")
    parser.add_argument(
        "--execute",
        type=Path,
        help="run each payload through this executable (receives payload path as argv[1])",
    )
    parser.add_argument(
        "--require-sanitizers",
        action="store_true",
        help="fail unless ASAN/UBSAN/LSAN environment markers are present",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=DEFAULT_TIMEOUT_MS,
        help=f"per-case executor timeout (default {DEFAULT_TIMEOUT_MS}, max {MAX_TIMEOUT_MS})",
    )
    parser.add_argument("--write", type=Path, help="write canonical report JSON to this path")
    parser.add_argument("--validate", type=Path, help="validate an existing report file")
    arguments = parser.parse_args(argv)
    try:
        if arguments.timeout_ms < 1 or arguments.timeout_ms > MAX_TIMEOUT_MS:
            raise common.CodecV2Error("timeout-ms is out of bounds")
        if arguments.validate is not None:
            decode_report(
                arguments.validate.read_bytes(),
                corpus_root=arguments.corpus if arguments.corpus.exists() else None,
            )
            print(f"valid {REPORT_ID}: corpus={fuzz.CORPUS_ID}")
            return 0
        if arguments.dry_run and arguments.execute is not None:
            raise common.CodecV2Error("dry-run and execute are mutually exclusive")
        if arguments.dry_run:
            report = build_dry_run_report(arguments.corpus)
        elif arguments.execute is not None:
            report = execute_corpus(
                arguments.corpus,
                arguments.execute,
                timeout_ms=arguments.timeout_ms,
                require_sanitizers=arguments.require_sanitizers,
            )
        else:
            raise common.CodecV2Error("one of --dry-run or --execute is required")
        encoded = common.canonical_bytes(report)
        if arguments.write is not None:
            arguments.write.write_bytes(encoded)
        else:
            print(encoded.decode("utf-8"))
        print(
            f"wrote {REPORT_ID}: mode={report['execution_mode']}, "
            f"cases={len(report['case_results'])}, promotion_evidence_eligible=false",
            file=sys.stderr,
        )
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF production-entry security report failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
