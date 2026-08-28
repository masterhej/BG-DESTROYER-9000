#!/usr/bin/env python3
"""Record semantic evidence for the frozen procedural AVIF definition input.

This qualification-only producer validates hidden-RGB, soft-alpha, and
transform-free encode preconditions using the checked-in procedural generator.
It does not create fixture manifest entries or claim promotion evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Any, Sequence

import codec_v2 as common

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_avif_raster_fixture as raster  # noqa: E402


REPORT_ID = "bgd-avif-semantic-evidence-v1"
REPORT_HASH_CONTRACT = "bgd-contract-value-canonical-json-sha256-v1"


def _report_sha256(report: dict[str, Any]) -> str:
    return common.self_digest(REPORT_ID, report, "report_sha256")


def build_report() -> dict[str, Any]:
    rgba, alpha = raster.generate_pixels()
    facts = raster._pixel_facts(rgba, alpha)
    hidden = facts["hidden_rgb_at_zero_alpha"]
    alpha_facts = facts["alpha"]
    report_base = {
        "schema_version": 1,
        "report_id": REPORT_ID,
        "self_hash_contract": REPORT_HASH_CONTRACT,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "fixture_id": raster.FIXTURE_ID,
        "source_rgba_sha256": facts["source_rgba8"]["sha256"],
        "source_alpha_sha256": alpha_facts["sha256"],
        "hidden_rgb_sha256": hidden["sha256"],
        "semantic_classes": {
            "hidden-rgb-nonzero-at-zero-alpha": {
                "present": hidden["all_samples_nonzero"],
                "sample_count": hidden["sample_count"],
                "distinct_sample_count": hidden["distinct_sample_count"],
            },
            "soft-alpha-population": {
                "present": alpha_facts["partial_sample_count"] > 0,
                "partial_sample_count": alpha_facts["partial_sample_count"],
                "distinct_value_count": alpha_facts["distinct_value_count"],
                "all_u8_values_present": alpha_facts["all_u8_values_present"],
            },
            "transform-free-candidate-profile": {
                "present": True,
                "note": (
                    "Candidate encoder regressions reject irot/imir/clap/pasp/prem metadata; "
                    "this report binds only the source raster semantics."
                ),
            },
        },
        "limitations": [
            "This report is definition-input evidence only.",
            "No externally cached fixture license approval is claimed.",
            "No independent decode or v2 receipt is produced here.",
        ],
    }
    return {**report_base, "report_sha256": _report_sha256(report_base)}


def decode_report(data: bytes) -> dict[str, Any]:
    report = common.exact_object(
        common.decode_json(data, "AVIF semantic evidence report"),
        {
            "schema_version",
            "report_id",
            "self_hash_contract",
            "report_sha256",
            "qualification_only",
            "promotion_evidence_eligible",
            "fixture_id",
            "source_rgba_sha256",
            "source_alpha_sha256",
            "hidden_rgb_sha256",
            "semantic_classes",
            "limitations",
        },
        "report",
    )
    if report["schema_version"] != 1 or report["report_id"] != REPORT_ID:
        raise common.CodecV2Error("AVIF semantic evidence report identity/version is unsupported")
    if report["self_hash_contract"] != REPORT_HASH_CONTRACT:
        raise common.CodecV2Error("AVIF semantic evidence report hash contract is unsupported")
    if report["qualification_only"] is not True:
        raise common.CodecV2Error("AVIF semantic evidence report must remain qualification-only")
    if report["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("AVIF semantic evidence report cannot be promotion evidence")
    if report["fixture_id"] != raster.FIXTURE_ID:
        raise common.CodecV2Error("AVIF semantic evidence fixture id drift")
    if report["source_rgba_sha256"] != raster.EXPECTED_RGBA8_SHA256:
        raise common.CodecV2Error("AVIF semantic evidence source RGBA hash drift")
    if report["source_alpha_sha256"] != raster.EXPECTED_ALPHA8_SHA256:
        raise common.CodecV2Error("AVIF semantic evidence source alpha hash drift")
    if report["hidden_rgb_sha256"] != raster.EXPECTED_HIDDEN_RGB_SHA256:
        raise common.CodecV2Error("AVIF semantic evidence hidden RGB hash drift")
    classes = report["semantic_classes"]
    if not isinstance(classes, dict):
        raise common.CodecV2Error("AVIF semantic evidence classes must be an object")
    hidden = classes.get("hidden-rgb-nonzero-at-zero-alpha")
    soft = classes.get("soft-alpha-population")
    transform = classes.get("transform-free-candidate-profile")
    if not isinstance(hidden, dict) or hidden.get("present") is not True:
        raise common.CodecV2Error("hidden-rgb semantic class is vacuous")
    if not isinstance(soft, dict) or soft.get("present") is not True:
        raise common.CodecV2Error("soft-alpha semantic class is vacuous")
    if not isinstance(transform, dict) or transform.get("present") is not True:
        raise common.CodecV2Error("transform-free semantic class is vacuous")
    if report["report_sha256"] != _report_sha256(report):
        raise common.CodecV2Error("AVIF semantic evidence report self-hash mismatch")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", type=Path)
    arguments = parser.parse_args(argv)
    try:
        if arguments.validate is not None:
            decode_report(arguments.validate.read_bytes())
            print(f"valid {REPORT_ID}: fixture={raster.FIXTURE_ID}")
            return 0
        report = build_report()
        print(common.canonical_bytes(report).decode("utf-8"))
    except (common.CodecV2Error, raster.FixtureGenerationError, OSError, ValueError) as error:
        print(f"AVIF semantic evidence failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
