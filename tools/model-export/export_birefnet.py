#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch

from export_tools.inputs import synthetic_input
from export_tools.metrics import error_metrics, tensor_summary, threshold_results
from export_tools.model import (
    FinalAlphaWrapper,
    configure_determinism,
    load_reference_model,
    register_deform_conv_exporter,
)
from export_tools.onnx_validation import (
    canonicalize_model,
    create_cpu_session,
    validate_model,
)
from export_tools.provenance import (
    ProvenanceError,
    load_source_manifest,
    sha256_file,
    verify_source_dir,
)
from export_tools.reporting import (
    DEFORM_EXPORTER_REVISION,
    environment_report,
    invoked_command,
    write_json_atomic,
)


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_FILENAME = "birefnet-lite-matting-fp32-opset17.onnx"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export the immutable BiRefNet-lite-matting checkpoint to ONNX."
    )
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument(
        "--source-manifest", type=Path, default=SCRIPT_DIR / "sources.json"
    )
    parser.add_argument(
        "--output", type=Path, default=SCRIPT_DIR / "artifacts" / DEFAULT_FILENAME
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=SCRIPT_DIR / "reports" / "birefnet-export.json",
    )
    parser.add_argument(
        "--force", action="store_true", help="replace an existing output only after validation"
    )
    return parser.parse_args()


def _validate_output_path(path: Path, force: bool) -> None:
    if path.suffix.lower() != ".onnx":
        raise ValueError("output filename must end in .onnx")
    if path.exists() and not force:
        raise FileExistsError(f"output already exists (pass --force to replace it): {path}")
    path.parent.mkdir(parents=True, exist_ok=True)


def _assert_alpha_contract(alpha: np.ndarray, label: str) -> dict[str, Any]:
    summary = tensor_summary(alpha)
    if summary["shape"] != [1, 1, 1024, 1024] or summary["dtype"] != "float32":
        raise RuntimeError(f"{label} returned the wrong tensor contract: {summary}")
    if not summary["finite"]:
        raise RuntimeError(f"{label} returned NaN or infinity")
    if summary["minimum"] < 0.0 or summary["maximum"] > 1.0:
        raise RuntimeError(f"{label} returned alpha outside [0,1]: {summary}")
    return summary


def export_model(args: argparse.Namespace) -> dict[str, Any]:
    source_manifest_path = args.source_manifest.resolve()
    source_dir = args.source_dir.resolve()
    output = args.output.resolve()
    report_path = args.report.resolve()
    _validate_output_path(output, args.force)
    if output == report_path:
        raise ValueError("output and report paths must differ")

    manifest = load_source_manifest(source_manifest_path)
    verified_sources = verify_source_dir(source_manifest_path, source_dir)
    configure_determinism()
    model = load_reference_model(source_dir)
    wrapper = FinalAlphaWrapper(model).to(device="cpu", dtype=torch.float32).eval()
    input_array, input_metadata = synthetic_input("ramp")
    input_tensor = torch.from_numpy(input_array)

    reference_started = time.perf_counter()
    with torch.inference_mode():
        reference = wrapper(input_tensor).detach().cpu().numpy()
    reference_seconds = time.perf_counter() - reference_started
    reference_summary = _assert_alpha_contract(reference, "PyTorch reference")

    register_deform_conv_exporter()
    temporary = output.with_name(f".{output.name}.export.part")
    temporary.unlink(missing_ok=True)
    try:
        export_started = time.perf_counter()
        torch.onnx.export(
            wrapper,
            input_tensor,
            str(temporary),
            export_params=True,
            opset_version=17,
            do_constant_folding=True,
            input_names=["input_image"],
            output_names=["alpha"],
            training=torch.onnx.TrainingMode.EVAL,
            keep_initializers_as_inputs=False,
            dynamic_axes=None,
            dynamo=False,
            verbose=False,
        )
        export_seconds = time.perf_counter() - export_started

        canonicalize_model(
            temporary,
            {
                "bg_destroyer.activation": "sigmoid-in-graph",
                "bg_destroyer.deform_exporter_revision": DEFORM_EXPORTER_REVISION,
                "bg_destroyer.input": "input_image:float32:[1,3,1024,1024]:NCHW",
                "bg_destroyer.model_id": manifest["model"]["id"],
                "bg_destroyer.output": "alpha:float32:[1,1,1024,1024]:NCHW",
                "bg_destroyer.source_checkpoint_sha256": next(
                    item.sha256
                    for item in verified_sources
                    if item.role == "source-checkpoint"
                ),
                "bg_destroyer.source_revision": manifest["model"]["revision"],
            },
        )
        graph = validate_model(temporary)
        session, runtime = create_cpu_session(temporary)
        runtime_started = time.perf_counter()
        candidate = session.run(["alpha"], {"input_image": input_array})[0]
        runtime_seconds = time.perf_counter() - runtime_started
        candidate_summary = _assert_alpha_contract(candidate, "ONNX Runtime")
        parity_metrics = error_metrics(reference, candidate)
        parity = threshold_results(parity_metrics)
        if not parity["passed"]:
            raise RuntimeError(f"synthetic PyTorch/ORT parity gate failed: {parity}")

        os.replace(temporary, output)
        artifact_hash, artifact_size = sha256_file(output)
    finally:
        temporary.unlink(missing_ok=True)

    report: dict[str, Any] = {
        "schema_version": 1,
        "status": "passed",
        "artifact": {
            "filename": output.name,
            "path": str(output),
            "sha256": artifact_hash,
            "size_bytes": artifact_size,
        },
        "source": {
            "manifest": str(source_manifest_path),
            "model": manifest["model"],
            "files": [item.as_dict() for item in verified_sources],
        },
        "export": {
            "command": invoked_command(),
            "opset": 17,
            "precision": "float32",
            "fixed_shape": True,
            "constant_folding": True,
            "legacy_torch_exporter": True,
            "sigmoid_in_graph": True,
            "final_prediction_only": True,
            "seconds": export_seconds,
        },
        "graph_validation": graph,
        "runtime_validation": {
            **runtime,
            "input": input_metadata,
            "reference": reference_summary,
            "candidate": candidate_summary,
            "reference_seconds": reference_seconds,
            "runtime_seconds": runtime_seconds,
            "error_metrics": parity_metrics,
            "thresholds": parity,
            "status": "passed",
        },
        "environment": environment_report(),
    }
    write_json_atomic(report_path, report)
    return report


def main() -> int:
    args = parse_args()
    try:
        report = export_model(args)
    except (ProvenanceError, OSError, RuntimeError, ValueError) as error:
        raise SystemExit(f"export failed: {error}") from error
    artifact = report["artifact"]
    print(
        f"export passed: {artifact['path']} "
        f"({artifact['size_bytes']} bytes, sha256 {artifact['sha256']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
