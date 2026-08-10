#!/usr/bin/env python3
"""Revalidate a raw AVIF v4 source-build bundle through a path-free v1 bridge.

The descriptor is never a trust token.  Every validation call derives the exact
report path from its digest and reconsumes the complete external bundle through
``validate_source_build_payload_v1``.  This subordinate bridge satisfies none of
the registry's four promotion payload bridges.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import codec_v2 as common
import validate_source_build as source_build
from verified_files import VerifiedFileError, read_verified_bytes


DESCRIPTOR_ID = "bgd-codec-source-build-payload-descriptor-v1"
FACTS_CONTRACT = "bgd-avif-source-build-validated-facts-v1"
CONSUMER_CONTRACT_ID = "bgd-codec-source-build-consumer-contract-set-v1"
DISPOSITION = "validated-diagnostic-source-build"
SCHEMA_PATH = "codecs/qualification/v2/source-build-payload-descriptor.schema.json"
SCRIPT_PATH = Path(__file__).resolve()

CONTRACT_SOURCES = (
    ("codec-v2-shared-validator", "tools/codec-qualification/codec_v2.py"),
    (
        "source-build-v4-validator",
        "tools/codec-qualification/validate_source_build.py",
    ),
    (
        "candidate-registry-v1-validator",
        "tools/codec-qualification/validate_registry.py",
    ),
    ("verified-files-v1-reader", "tools/codec-qualification/verified_files.py"),
    ("source-build-payload-v1-schema", SCHEMA_PATH),
    (
        "source-build-payload-v1-bridge-validator",
        "tools/codec-qualification/validate_source_build_bridge.py",
    ),
)

DESCRIPTOR_FIELDS = {
    "schema_version",
    "descriptor_id",
    "canonical_hash_contract",
    "descriptor_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "candidate_promotion_claim",
    "registry_gate_effect",
    "satisfies_registry_payload_bridges",
    "disposition",
    "payload_profile",
    "consumer_contract_id",
    "consumer_contract_sha256",
    "validated_facts",
    "validated_facts_sha256",
}
FACT_FIELDS = {
    "registry",
    "candidate",
    "target",
    "report",
    "inventory",
    "counts",
    "runtime_probe",
    "validated_negative_claims",
}
REGISTRY_FIELDS = {"registry_id", "sha256", "size_bytes"}
CANDIDATE_FIELDS = {"candidate_id", "candidate_record_sha256"}
REPORT_FIELDS = {"report_id", "schema_version", "sha256", "size_bytes"}
INVENTORY_FIELDS = {"inventory_id", "schema_version", "sha256", "size_bytes"}
COUNT_FIELDS = {"clean_runs", "commands", "artifacts", "source_snapshots"}
PROBE_FIELDS = {"sha256", "size_bytes", "roundtrip_contract"}


@dataclass(frozen=True)
class ValidatedSourceBuildBridgeV1:
    descriptor_sha256: str
    validated_facts_sha256: str
    consumer_contract_sha256: str
    disposition: str
    target: str
    report_sha256: str
    inventory_sha256: str


def _source_binding(role: str, relative: str) -> dict[str, Any]:
    path = common.REPOSITORY_ROOT / relative
    try:
        data = read_verified_bytes(
            path,
            f"source-build bridge contract source {role}",
            maximum=common.MAX_JSON_BYTES,
            minimum=1,
        )
    except VerifiedFileError as error:
        raise common.CodecV2Error(str(error)) from error
    return {
        "role": role,
        "path": relative,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


def consumer_contract_sources() -> list[dict[str, Any]]:
    return [_source_binding(role, relative) for role, relative in CONTRACT_SOURCES]


def consumer_contract_sha256() -> str:
    return common.canonical_digest(
        CONSUMER_CONTRACT_ID, consumer_contract_sources()
    )


def descriptor_sha256(descriptor: dict[str, Any]) -> str:
    return common.self_digest(DESCRIPTOR_ID, descriptor, "descriptor_sha256")


def _validate_hash(value: Any, label: str) -> str:
    digest = common.digest(value, label)
    if digest == "0" * 64:
        raise common.CodecV2Error(f"{label} must not be all zero")
    return digest


def _validate_hash_size(
    value: Any, fields: set[str], label: str, *, id_field: str, expected_id: str,
    expected_version: int,
) -> dict[str, Any]:
    result = common.exact_object(value, fields, label)
    if result[id_field] != expected_id or result["schema_version"] != expected_version:
        raise common.CodecV2Error(f"{label} identity/version is unsupported")
    _validate_hash(result["sha256"], f"{label}.sha256")
    common.integer(result["size_bytes"], f"{label}.size_bytes", 1, common.MAX_FILE_BYTES)
    return result


def decode_descriptor(data: bytes) -> dict[str, Any]:
    descriptor = common.exact_object(
        common.decode_json(data, "source-build payload descriptor"),
        DESCRIPTOR_FIELDS,
        "source_build_payload",
    )
    if descriptor["schema_version"] != 1 or descriptor["descriptor_id"] != DESCRIPTOR_ID:
        raise common.CodecV2Error("source-build payload descriptor identity/version is unsupported")
    if descriptor["canonical_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("source-build payload hash contract is unsupported")
    if (
        descriptor["qualification_only"] is not True
        or descriptor["promotion_evidence_eligible"] is not False
        or descriptor["candidate_promotion_claim"] is not False
        or descriptor["registry_gate_effect"] != "none"
        or descriptor["satisfies_registry_payload_bridges"] != []
    ):
        raise common.CodecV2Error(
            "source-build payload must remain qualification-only and satisfy no registry bridge"
        )
    if descriptor["disposition"] != DISPOSITION:
        raise common.CodecV2Error("source-build payload disposition is unsupported")
    if descriptor["payload_profile"] != source_build.REPORT_ID:
        raise common.CodecV2Error("source-build payload profile is unsupported")
    if descriptor["consumer_contract_id"] != CONSUMER_CONTRACT_ID:
        raise common.CodecV2Error("source-build consumer contract identity is unsupported")
    _validate_hash(
        descriptor["consumer_contract_sha256"],
        "source_build_payload.consumer_contract_sha256",
    )

    facts = common.exact_object(
        descriptor["validated_facts"], FACT_FIELDS, "source_build_payload.validated_facts"
    )
    registry = common.exact_object(facts["registry"], REGISTRY_FIELDS, "validated_facts.registry")
    if registry["registry_id"] != source_build.validate_registry.REGISTRY_ID:
        raise common.CodecV2Error("validated source-build registry identity is unsupported")
    _validate_hash(registry["sha256"], "validated_facts.registry.sha256")
    common.integer(
        registry["size_bytes"], "validated_facts.registry.size_bytes", 1, source_build.MAX_REGISTRY_BYTES
    )
    candidate = common.exact_object(
        facts["candidate"], CANDIDATE_FIELDS, "validated_facts.candidate"
    )
    if candidate["candidate_id"] != source_build.CANDIDATE_ID:
        raise common.CodecV2Error("validated source-build candidate identity is unsupported")
    _validate_hash(
        candidate["candidate_record_sha256"],
        "validated_facts.candidate.candidate_record_sha256",
    )
    if facts["target"] != source_build.TARGET:
        raise common.CodecV2Error("validated source-build target is unsupported")
    _validate_hash_size(
        facts["report"],
        REPORT_FIELDS,
        "validated_facts.report",
        id_field="report_id",
        expected_id=source_build.REPORT_ID,
        expected_version=4,
    )
    _validate_hash_size(
        facts["inventory"],
        INVENTORY_FIELDS,
        "validated_facts.inventory",
        id_field="inventory_id",
        expected_id=source_build.INVENTORY_ID,
        expected_version=3,
    )
    counts = common.exact_object(facts["counts"], COUNT_FIELDS, "validated_facts.counts")
    if counts != {"clean_runs": 2, "commands": 34, "artifacts": 10, "source_snapshots": 3}:
        raise common.CodecV2Error("validated source-build counts are unsupported")
    probe = common.exact_object(facts["runtime_probe"], PROBE_FIELDS, "validated_facts.runtime_probe")
    _validate_hash(probe["sha256"], "validated_facts.runtime_probe.sha256")
    common.integer(
        probe["size_bytes"], "validated_facts.runtime_probe.size_bytes", 1, source_build.MAX_ARTIFACT_BYTES
    )
    if probe["roundtrip_contract"] != source_build.RUNTIME_PROBE_ROUNDTRIP_CONTRACT:
        raise common.CodecV2Error("validated runtime-probe contract is unsupported")
    negative = common.exact_object(
        facts["validated_negative_claims"],
        {key for key, _ in source_build.VALIDATED_NEGATIVE_CLAIMS},
        "validated_facts.validated_negative_claims",
    )
    if negative != dict(source_build.VALIDATED_NEGATIVE_CLAIMS):
        raise common.CodecV2Error("validated source-build negative claims drifted")
    expected_facts_hash = common.canonical_digest(FACTS_CONTRACT, facts)
    if descriptor["validated_facts_sha256"] != expected_facts_hash:
        raise common.CodecV2Error("validated source-build facts hash mismatch")
    if descriptor["descriptor_sha256"] != descriptor_sha256(descriptor):
        raise common.CodecV2Error("source-build payload descriptor self-hash mismatch")
    return descriptor


def descriptor_from_payload(
    payload: source_build.ValidatedSourceBuildPayloadV1,
) -> dict[str, Any]:
    facts = payload.contract_value()
    descriptor = {
        "schema_version": 1,
        "descriptor_id": DESCRIPTOR_ID,
        "canonical_hash_contract": common.CANONICAL_HASH_CONTRACT,
        "descriptor_sha256": "0" * 64,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "candidate_promotion_claim": False,
        "registry_gate_effect": "none",
        "satisfies_registry_payload_bridges": [],
        "disposition": DISPOSITION,
        "payload_profile": source_build.REPORT_ID,
        "consumer_contract_id": CONSUMER_CONTRACT_ID,
        "consumer_contract_sha256": consumer_contract_sha256(),
        "validated_facts": facts,
        "validated_facts_sha256": common.canonical_digest(FACTS_CONTRACT, facts),
    }
    descriptor["descriptor_sha256"] = descriptor_sha256(descriptor)
    return descriptor


def validate_bridge(
    data: bytes, *, bundle_root: Path
) -> ValidatedSourceBuildBridgeV1:
    descriptor = decode_descriptor(data)
    current_contract_hash = consumer_contract_sha256()
    if descriptor["consumer_contract_sha256"] != current_contract_hash:
        raise common.CodecV2Error(
            "source-build consumer contract differs from the executing checkout"
        )
    report_sha256 = descriptor["validated_facts"]["report"]["sha256"]
    report_path = (
        bundle_root
        / "evidence"
        / f"source-build-report.{report_sha256}.json"
    )
    try:
        payload = source_build.validate_source_build_payload_v1(
            report_path, bundle_root
        )
    except source_build.SourceBuildValidationError as error:
        raise common.CodecV2Error(
            f"raw source-build payload validation failed: {error}"
        ) from error
    expected = descriptor_from_payload(payload)
    if descriptor != expected:
        raise common.CodecV2Error(
            "source-build payload descriptor differs from freshly validated raw facts"
        )
    facts = descriptor["validated_facts"]
    return ValidatedSourceBuildBridgeV1(
        descriptor_sha256=descriptor["descriptor_sha256"],
        validated_facts_sha256=descriptor["validated_facts_sha256"],
        consumer_contract_sha256=current_contract_hash,
        disposition=descriptor["disposition"],
        target=facts["target"],
        report_sha256=facts["report"]["sha256"],
        inventory_sha256=facts["inventory"]["sha256"],
    )


def load_descriptor(path: Path) -> bytes:
    root = common.AnchoredRoot(path.parent, "source-build payload descriptor parent")
    return root.file(path.name).read_verified(
        "source-build payload descriptor", maximum=common.MAX_JSON_BYTES
    )


def _report_path(bundle_root: Path, report_sha256: str) -> Path:
    digest = _validate_hash(report_sha256, "report sha256")
    return bundle_root / "evidence" / f"source-build-report.{digest}.json"


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--descriptor", type=Path)
    selection.add_argument("--emit-report-sha256")
    parser.add_argument("--bundle-root", required=True, type=Path)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        if arguments.emit_report_sha256 is not None:
            report_path = _report_path(
                arguments.bundle_root, arguments.emit_report_sha256
            )
            try:
                payload = source_build.validate_source_build_payload_v1(
                    report_path, arguments.bundle_root
                )
            except source_build.SourceBuildValidationError as error:
                raise common.CodecV2Error(
                    f"raw source-build payload validation failed: {error}"
                ) from error
            descriptor = descriptor_from_payload(payload)
            sys.stdout.buffer.write(common.canonical_bytes(descriptor) + b"\n")
            return 0
        data = load_descriptor(arguments.descriptor)
        result = validate_bridge(data, bundle_root=arguments.bundle_root)
    except common.CodecV2Error as error:
        print(f"source-build payload bridge validation failed: {error}", file=sys.stderr)
        return 1
    print(
        f"valid {DESCRIPTOR_ID}: disposition={result.disposition}, "
        f"target={result.target}, promotion_evidence_eligible=false, "
        "satisfies_registry_payload_bridges=[]"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
