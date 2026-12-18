#!/usr/bin/env python3
"""Validate AVIF codec CVE review evidence for malformed-input security gates.

This qualification-only contract records pinned upstream component identities and
review cutoff facts. It does not claim human CVE approval, gate passage, or registry
promotion until a named reviewer attests component-specific disposition.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import codec_v2 as common


EVIDENCE_ID = "bgd-avif-cve-review-evidence-v1"
CANDIDATE_ID = "avif-libavif-1.4.2-dav1d-1.5.3-libaom-3.14.1"
CVE_REVIEW_CUTOFF = "2026-08-09"
PINNED_COMPONENTS: tuple[dict[str, str], ...] = (
    {
        "component_id": "libavif",
        "version": "1.4.2",
        "immutable_revision": "5240fc79fe5c2407e10afd35f5505ef6333ea49",
    },
    {
        "component_id": "dav1d",
        "version": "1.5.3",
        "immutable_revision": "b546257f770768b2c88258c533da38b91a06f737",
    },
    {
        "component_id": "libaom",
        "version": "3.14.1",
        "immutable_revision": "03087864cf4bea6abb0d28f95cf7843511413d8f",
    },
    {
        "component_id": "libgav1",
        "version": "independent-decoder-research",
        "immutable_revision": "7242c562cb83b18de96bd9a5df94bb1bff4fb329",
    },
)
EVIDENCE_FIELDS = {
    "schema_version",
    "evidence_id",
    "self_hash_contract",
    "evidence_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "candidate_id",
    "cve_review_cutoff",
    "pinned_components",
    "review_status",
    "human_cve_review_approval",
    "open_findings",
    "limitations",
}
COMPONENT_FIELDS = {"component_id", "version", "immutable_revision"}
FINDING_FIELDS = {"finding_id", "component_id", "status", "notes"}


def evidence_sha256(evidence: dict[str, Any]) -> str:
    return common.self_digest(EVIDENCE_ID, evidence, "evidence_sha256")


def build_evidence() -> dict[str, Any]:
    evidence_base = {
        "schema_version": 1,
        "evidence_id": EVIDENCE_ID,
        "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "candidate_id": CANDIDATE_ID,
        "cve_review_cutoff": CVE_REVIEW_CUTOFF,
        "pinned_components": [dict(component) for component in PINNED_COMPONENTS],
        "review_status": "pending",
        "human_cve_review_approval": False,
        "open_findings": [
            {
                "finding_id": "named-human-cve-disposition-pending",
                "component_id": "all-pinned-components",
                "status": "pending",
                "notes": (
                    "No named human has attested CVE disposition for the pinned libavif, "
                    "dav1d, libaom, and libgav1 revisions through the review cutoff."
                ),
            }
        ],
        "limitations": [
            "This evidence binds component identities and cutoff only.",
            "Automated CVE lookup is not a human review or promotion approval.",
            "Passed malformed_input_security still requires security-report and fuzz-corpus-index.",
        ],
    }
    return {**evidence_base, "evidence_sha256": evidence_sha256(evidence_base)}


def decode_evidence(data: bytes) -> dict[str, Any]:
    evidence = common.exact_object(
        common.decode_json(data, "AVIF CVE review evidence"),
        EVIDENCE_FIELDS,
        "evidence",
    )
    if evidence["schema_version"] != 1 or evidence["evidence_id"] != EVIDENCE_ID:
        raise common.CodecV2Error("AVIF CVE review evidence identity/version is unsupported")
    if evidence["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("AVIF CVE review evidence hash contract is unsupported")
    if evidence["qualification_only"] is not True:
        raise common.CodecV2Error("AVIF CVE review evidence must remain qualification-only")
    if evidence["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("AVIF CVE review evidence cannot be promotion evidence")
    if evidence["candidate_id"] != CANDIDATE_ID:
        raise common.CodecV2Error("AVIF CVE review evidence candidate binding drift")
    if evidence["cve_review_cutoff"] != CVE_REVIEW_CUTOFF:
        raise common.CodecV2Error("AVIF CVE review evidence cutoff drift")
    if evidence["review_status"] != "pending":
        raise common.CodecV2Error("AVIF CVE review evidence review status drift")
    if evidence["human_cve_review_approval"] is not False:
        raise common.CodecV2Error(
            "AVIF CVE review evidence cannot claim human approval until reviewed"
        )
    components = evidence["pinned_components"]
    if not isinstance(components, list) or len(components) != len(PINNED_COMPONENTS):
        raise common.CodecV2Error("AVIF CVE review evidence component count drift")
    for offset, component in enumerate(components):
        normalized = common.exact_object(
            component, COMPONENT_FIELDS, f"evidence.pinned_components[{offset}]"
        )
        expected = PINNED_COMPONENTS[offset]
        if normalized != expected:
            raise common.CodecV2Error(f"evidence.pinned_components[{offset}] drift")
    findings = evidence["open_findings"]
    if not isinstance(findings, list) or not findings:
        raise common.CodecV2Error("AVIF CVE review evidence must record open findings")
    for offset, finding in enumerate(findings):
        normalized = common.exact_object(finding, FINDING_FIELDS, f"evidence.open_findings[{offset}]")
        common.identifier(normalized["finding_id"], f"evidence.open_findings[{offset}].finding_id")
        if normalized["status"] not in {"pending", "accepted-risk", "mitigated", "blocked"}:
            raise common.CodecV2Error(f"evidence.open_findings[{offset}].status is unsupported")
    limitations = evidence["limitations"]
    if not isinstance(limitations, list) or not limitations:
        raise common.CodecV2Error("AVIF CVE review evidence must record limitations")
    if evidence["evidence_sha256"] != evidence_sha256(evidence):
        raise common.CodecV2Error("AVIF CVE review evidence self-hash mismatch")
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", type=Path, help="validate an existing evidence file")
    parser.add_argument("--write", type=Path, help="write canonical evidence JSON")
    arguments = parser.parse_args(argv)
    try:
        if arguments.validate is not None:
            decode_evidence(arguments.validate.read_bytes())
            print(f"valid {EVIDENCE_ID}: candidate={CANDIDATE_ID}, review_status=pending")
            return 0
        evidence = build_evidence()
        encoded = common.canonical_bytes(evidence)
        if arguments.write is not None:
            arguments.write.write_bytes(encoded)
        else:
            print(encoded.decode("utf-8"))
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF CVE review evidence failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
