#!/usr/bin/env python3
from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import torch

from export_tools.inputs import load_image_input, synthetic_input
from export_tools.metrics import error_metrics, tensor_summary, threshold_results
from export_tools.model import FinalAlphaWrapper, configure_determinism, load_reference_model
from export_tools.onnx_validation import create_cpu_session, validate_model
from export_tools.provenance import sha256_file, verify_source_dir
from export_tools.reporting import environment_report, invoked_command, write_json_atomic


SCRIPT_DIR = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare BiRefNet PyTorch FP32 and ONNX Runtime CPU alpha tensors."
    )
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument(
        "--source-manifest", type=Path, default=SCRIPT_DIR / "sources.json"
    )
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--input", type=Path, action="append", default=[])
    parser.add_argument("--report", type=Path, required=True)
    return parser.parse_args()


def run_parity(args: argparse.Namespace) -> dict[str, Any]:
    sources = verify_source_dir(args.source_manifest.resolve(), args.source_dir.resolve())
    graph = validate_model(args.model.resolve())
    model_hash, model_size = sha256_file(args.model.resolve())
    configure_determinism()
    wrapper = FinalAlphaWrapper(load_reference_model(args.source_dir.resolve())).eval()
    session, runtime = create_cpu_session(args.model.resolve())

    cases: list[tuple[Any, dict[str, Any]]] = []
    if args.input:
        cases.extend(load_image_input(path.resolve()) for path in args.input)
    else:
        cases.extend(synthetic_input(name) for name in ("zeros", "ramp", "noise"))

    results = []
    for input_array, input_metadata in cases:
        started = time.perf_counter()
        with torch.inference_mode():
            reference = wrapper(torch.from_numpy(input_array)).detach().cpu().numpy()
        reference_seconds = time.perf_counter() - started
        started = time.perf_counter()
        candidate = session.run(["alpha"], {"input_image": input_array})[0]
        runtime_seconds = time.perf_counter() - started
        metrics = error_metrics(reference, candidate)
        thresholds = threshold_results(metrics)
        reference_summary = tensor_summary(reference)
        candidate_summary = tensor_summary(candidate)
        range_passed = (
            reference_summary["finite"]
            and candidate_summary["finite"]
            and reference_summary["minimum"] >= 0.0
            and reference_summary["maximum"] <= 1.0
            and candidate_summary["minimum"] >= 0.0
            and candidate_summary["maximum"] <= 1.0
        )
        results.append(
            {
                "input": input_metadata,
                "reference": reference_summary,
                "candidate": candidate_summary,
                "error_metrics": metrics,
                "thresholds": thresholds,
                "range_passed": range_passed,
                "reference_seconds": reference_seconds,
                "runtime_seconds": runtime_seconds,
                "passed": thresholds["passed"] and range_passed,
            }
        )

    report = {
        "schema_version": 1,
        "status": "passed" if all(item["passed"] for item in results) else "failed",
        "command": invoked_command(),
        "artifact": {
            "path": str(args.model.resolve()),
            "sha256": model_hash,
            "size_bytes": model_size,
        },
        "verified_sources": [item.as_dict() for item in sources],
        "graph_validation": graph,
        "runtime": runtime,
        "environment": environment_report(),
        "cases": results,
        "gate": {
            "mean_absolute_error_maximum": 1e-4,
            "percentile_99_9_absolute_error_maximum": 1e-3,
            "max_absolute_error_maximum": 1e-2,
            "finite_and_unit_interval_required": True,
            "all_cases_must_pass": True,
        },
    }
    write_json_atomic(args.report.resolve(), report)
    return report


def main() -> int:
    args = parse_args()
    report = run_parity(args)
    print(f"parity {report['status']}: {args.report.resolve()}")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
