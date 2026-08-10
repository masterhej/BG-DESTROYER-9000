#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from export_tools.onnx_validation import canonical_graph_sha256, validate_model
from export_tools.provenance import sha256_file
from export_tools.reporting import environment_report, invoked_command, write_json_atomic


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Require two clean ONNX exports to have byte-identical identities."
    )
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    first = args.first.resolve()
    second = args.second.resolve()
    first_graph = validate_model(first)
    second_graph = validate_model(second)
    first_hash, first_size = sha256_file(first)
    second_hash, second_size = sha256_file(second)
    first_canonical = canonical_graph_sha256(first)
    second_canonical = canonical_graph_sha256(second)
    byte_identical = first_hash == second_hash and first_size == second_size
    graph_equivalent = first_canonical == second_canonical
    report = {
        "schema_version": 1,
        "status": "passed" if byte_identical else "failed",
        "command": invoked_command(),
        "first": {
            "path": str(first),
            "sha256": first_hash,
            "size_bytes": first_size,
            "canonical_graph_sha256": first_canonical,
            "graph": first_graph,
        },
        "second": {
            "path": str(second),
            "sha256": second_hash,
            "size_bytes": second_size,
            "canonical_graph_sha256": second_canonical,
            "graph": second_graph,
        },
        "byte_identical": byte_identical,
        "canonical_graph_equivalent": graph_equivalent,
        "gate": "byte identity is required; graph equivalence is diagnostic only",
        "environment": environment_report(),
    }
    write_json_atomic(args.report.resolve(), report)
    print(f"reproducibility {report['status']}: {args.report.resolve()}")
    return 0 if byte_identical else 1


if __name__ == "__main__":
    raise SystemExit(main())
