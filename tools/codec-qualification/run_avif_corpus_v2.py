#!/usr/bin/env python3
"""Run every descriptor-bound AVIF encode case through the independent join chain.

This qualification-only producer chains the existing candidate supervisor and
independent join adapters. It emits a diagnostic corpus report only; it is not a
reviewed v2 result attestation and cannot be promotion evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import codec_v2 as common
import run_avif_independent_join_v2 as join
import validate_run_v2 as run_validator


EXIT_FAILURE = 70
REPORT_ID = "bgd-avif-corpus-diagnostic-v1"
REPORT_HASH_CONTRACT = "bgd-contract-value-canonical-json-sha256-v1"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _report_sha256(report: dict[str, Any]) -> str:
    return common.self_digest(REPORT_ID, report, "report_sha256")


def _case_entry(
    *,
    case_id: str,
    gate: str,
    disposition: str,
    outcome: str,
    independent_join_sha256: str | None,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "gate": gate,
        "disposition": disposition,
        "outcome": outcome,
        "independent_join_sha256": independent_join_sha256,
        "promotion_evidence_eligible": False,
    }


def run_corpus(*, descriptor: Path, input_root: Path) -> dict[str, Any]:
    """Execute every accepted AVIF encode case bound by the descriptor."""

    context = run_validator.load_descriptor(descriptor, input_root=input_root)
    case_entries: list[dict[str, Any]] = []
    started_at = _utc_now()

    for case_id in sorted(context.cases):
        case = context.cases[case_id]
        gate = case["gate"]
        disposition = case["disposition"]
        if gate != "avif-encode" or disposition != "accepted":
            case_entries.append(
                _case_entry(
                    case_id=case_id,
                    gate=gate,
                    disposition=disposition,
                    outcome="skipped-non-accepted-encode",
                    independent_join_sha256=None,
                )
            )
            continue

        with tempfile.TemporaryFile() as join_output:
            join.run_join(
                descriptor=descriptor,
                input_root=input_root,
                case_id=case_id,
                output=join_output,
            )
            join_output.seek(0)
            join_digest = hashlib.sha256()
            while True:
                chunk = join_output.read(64 * 1024)
                if not chunk:
                    break
                join_digest.update(chunk)
            independent_join_sha256 = join_digest.hexdigest()
        case_entries.append(
            _case_entry(
                case_id=case_id,
                gate=gate,
                disposition=disposition,
                outcome="accepted-encode-independent-join",
                independent_join_sha256=independent_join_sha256,
            )
        )

    finished_at = _utc_now()
    report_base = {
        "schema_version": 1,
        "report_id": REPORT_ID,
        "self_hash_contract": REPORT_HASH_CONTRACT,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "result_attestation_eligible": False,
        "descriptor_sha256": context.descriptor_sha256,
        "fixture_manifest_sha256": context.descriptor["fixtures"]["manifest"]["sha256"],
        "fixture_status": context.descriptor["fixtures"]["fixture_status"],
        "timing": {
            "started_at_utc": started_at,
            "finished_at_utc": finished_at,
            "duration_milliseconds": 0,
        },
        "case_entries": case_entries,
        "limitations": [
            "This diagnostic report is not a v2 result attestation.",
            "No external fixture license approval is claimed.",
            "No retained result artifacts or independent receipts are written.",
        ],
    }
    return {**report_base, "report_sha256": _report_sha256(report_base)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor", required=True, type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    arguments = parser.parse_args(argv)
    try:
        report = run_corpus(
            descriptor=arguments.descriptor,
            input_root=arguments.input_root,
        )
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF corpus v2 run failed: {error}", file=sys.stderr)
        return EXIT_FAILURE
    print(common.canonical_bytes(report).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
