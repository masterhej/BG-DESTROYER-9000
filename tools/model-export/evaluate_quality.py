#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from export_tools.quality_report import QualityReportError, evaluate_quality_paths
from export_tools.reporting import write_json_atomic


DEFAULT_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = DEFAULT_REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.json"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compare hash-pinned raw alpha predictions with the BG Destroyer golden "
            "corpus. This command performs no network access."
        )
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--corpus-cache", type=Path, required=True)
    parser.add_argument("--baseline-index", type=Path, required=True)
    parser.add_argument(
        "--candidate-index",
        type=Path,
        action="append",
        required=True,
        help="candidate prediction index; repeat to compare multiple candidates",
    )
    parser.add_argument(
        "--human-review",
        type=Path,
        action="append",
        default=[],
        help=(
            "content-addressed human-review attestation; repeat for multiple "
            "candidates (the attestation binds itself to one prediction set)"
        ),
    )
    parser.add_argument("--report", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        report = evaluate_quality_paths(
            arguments.manifest,
            arguments.corpus_cache,
            arguments.baseline_index,
            arguments.candidate_index,
            arguments.human_review,
        )
        output = arguments.report.expanduser().resolve()
        write_json_atomic(output, report)
    except (QualityReportError, OSError) as error:
        print(f"quality report error: {error}", file=sys.stderr)
        return 2
    promotion_status = report["promotion_eligibility"]["status"]
    print(
        f"quality numeric {report['numeric_status']}; "
        f"promotion {promotion_status}: {output}"
    )
    return 0 if promotion_status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
