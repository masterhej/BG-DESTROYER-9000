#!/usr/bin/env python3
"""Validate external fixture license evidence for AVIF qualification v2.

This validator checks only the static license-evidence contract. It does not
approve redistribution, generated-media licensing, or fixture-manifest promotion.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import codec_v2 as common


EVIDENCE_ID = "bgd-external-fixture-license-evidence-v1"
EVIDENCE_FIELDS = {
    "schema_version",
    "evidence_id",
    "self_hash_contract",
    "evidence_sha256",
    "qualification_only",
    "fixture_id",
    "media_kind",
    "license",
    "human_license_approval",
    "redistribution_approval",
    "fixture_manifest_entry_approval",
    "limitations",
}
LICENSE_FIELDS = {
    "license_id",
    "spdx",
    "distribution",
    "review_status",
    "reviewer_name",
    "review_date",
    "source",
    "generated_media",
}


def evidence_sha256(evidence: dict[str, Any]) -> str:
    return common.self_digest(EVIDENCE_ID, evidence, "evidence_sha256")


def decode_evidence(data: bytes) -> dict[str, Any]:
    evidence = common.exact_object(
        common.decode_json(data, "external fixture license evidence"),
        EVIDENCE_FIELDS,
        "evidence",
    )
    if evidence["schema_version"] != 1 or evidence["evidence_id"] != EVIDENCE_ID:
        raise common.CodecV2Error("external fixture license evidence identity/version is unsupported")
    if evidence["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("external fixture license evidence hash contract is unsupported")
    if evidence["qualification_only"] is not True:
        raise common.CodecV2Error("external fixture license evidence must remain qualification-only")
    common.identifier(evidence["fixture_id"], "evidence.fixture_id")
    if evidence["media_kind"] != "external-cache-only":
        raise common.CodecV2Error("external fixture license evidence media kind is unsupported")
    license_record = common.exact_object(
        evidence["license"], LICENSE_FIELDS, "evidence.license"
    )
    common.identifier(license_record["license_id"], "evidence.license.license_id")
    if not license_record["spdx"]:
        raise common.CodecV2Error("external fixture license evidence requires an SPDX expression")
    if license_record["distribution"] not in {"redistributable", "research-only", "blocked"}:
        raise common.CodecV2Error("external fixture license distribution is unsupported")
    if license_record["review_status"] not in {"approved", "pending", "rejected"}:
        raise common.CodecV2Error("external fixture license review status is unsupported")
    if not isinstance(license_record["reviewer_name"], str) or not license_record["reviewer_name"].strip():
        raise common.CodecV2Error("external fixture license reviewer name is required")
    common.identifier(license_record["review_date"], "evidence.license.review_date")
    source = common.exact_object(
        license_record["source"], {"kind", "path", "sha256", "size_bytes"}, "evidence.license.source"
    )
    if source["kind"] != "external-license-document":
        raise common.CodecV2Error("external fixture license source kind is unsupported")
    common.digest(source["sha256"], "evidence.license.source.sha256")
    common.integer(
        source["size_bytes"],
        "evidence.license.source.size_bytes",
        1,
        common.MAX_FILE_BYTES,
    )
    generated = common.exact_object(
        license_record["generated_media"],
        {"kind", "approval_required", "approved"},
        "evidence.license.generated_media",
    )
    if generated["kind"] != "fixture-derived-media":
        raise common.CodecV2Error("external fixture generated-media kind is unsupported")
    if generated["approval_required"] is not True:
        raise common.CodecV2Error("external fixture generated-media approval must be required")
    if evidence["human_license_approval"] is not False:
        raise common.CodecV2Error(
            "external fixture license evidence cannot claim human license approval until reviewed"
        )
    if evidence["redistribution_approval"] is not False:
        raise common.CodecV2Error(
            "external fixture license evidence cannot claim redistribution approval until reviewed"
        )
    if evidence["fixture_manifest_entry_approval"] is not False:
        raise common.CodecV2Error(
            "external fixture license evidence cannot claim fixture-manifest approval until reviewed"
        )
    limitations = evidence["limitations"]
    if not isinstance(limitations, list) or not limitations:
        raise common.CodecV2Error("external fixture license evidence must record limitations")
    for index, limitation in enumerate(limitations):
        if not isinstance(limitation, str) or not limitation.strip():
            raise common.CodecV2Error(f"evidence.limitations[{index}] must be a nonempty string")
    if evidence["evidence_sha256"] != evidence_sha256(evidence):
        raise common.CodecV2Error("external fixture license evidence self-hash mismatch")
    return evidence


def load_evidence(path: Path) -> dict[str, Any]:
    root = common.AnchoredRoot(path.parent, "external fixture license evidence parent")
    data = root.file(path.name).read_verified(
        "external fixture license evidence", maximum=common.MAX_JSON_BYTES
    )
    return decode_evidence(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    arguments = parser.parse_args(argv)
    try:
        evidence = load_evidence(arguments.evidence)
        print(
            f"valid {EVIDENCE_ID}: fixture={evidence['fixture_id']}, "
            "human_license_approval=false, promotion_blocked=true"
        )
    except common.CodecV2Error as error:
        print(f"external fixture license evidence validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
