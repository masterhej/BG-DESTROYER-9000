#!/usr/bin/env python3
"""Validate a diagnostic independent-container-decode receipt.

The receipt is a static cross-binding.  Validation never invokes the named
decoder and therefore cannot replace source review of its independence.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import codec_v2 as common


RECEIPT_ID = "bgd-codec-independent-decode-receipt-v1"
INVOCATION_CONTRACT = "bgd-codec-independent-decode-invocation-v1"
PIXEL_FACTS_CONTRACT = "bgd-codec-oriented-pixel-facts-v1"

RECEIPT_FIELDS = {
    "schema_version",
    "receipt_id",
    "self_hash_contract",
    "receipt_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "generator",
    "invocation",
    "result",
    "timing",
    "exit",
}
GENERATOR_FIELDS = {
    "generator_id",
    "implementation_family",
    "immutable_revision",
    "source_archive_sha256",
    "protocol_id",
    "executable",
    "recipe",
}
HASH_SIZE_FIELDS = {"sha256", "size_bytes"}
INVOCATION_FIELDS = {
    "invocation_sha256",
    "input_container",
    "environment",
    "network_access",
    "system_codec_access",
    "process_isolation",
    "timeout_milliseconds",
    "address_space_limit_bytes",
    "worker_limit",
}
INPUT_FIELDS = {
    "artifact_id",
    "role",
    "sha256",
    "size_bytes",
    "media_type",
}
RESULT_FIELDS = {
    "outcome",
    "rgba_artifact_id",
    "rgba_sha256",
    "rgba_size_bytes",
    "alpha_artifact_id",
    "alpha_sha256",
    "alpha_size_bytes",
    "pixel_facts",
    "pixel_facts_sha256",
}
EXIT_FIELDS = {"kind", "code", "signal", "timed_out"}


def _hash_size(value: Any, label: str) -> dict[str, Any]:
    binding = common.exact_object(value, HASH_SIZE_FIELDS, label)
    common.digest(binding["sha256"], f"{label}.sha256")
    common.integer(binding["size_bytes"], f"{label}.size_bytes", 1, common.MAX_FILE_BYTES)
    return binding


def receipt_sha256(receipt: dict[str, Any]) -> str:
    return common.self_digest(RECEIPT_ID, receipt, "receipt_sha256")


def decode_receipt(data: bytes) -> dict[str, Any]:
    receipt = common.exact_object(
        common.decode_json(data, "independent decode receipt"),
        RECEIPT_FIELDS,
        "receipt",
    )
    if receipt["schema_version"] != 1 or receipt["receipt_id"] != RECEIPT_ID:
        raise common.CodecV2Error("independent decode receipt identity/version is unsupported")
    if receipt["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("independent decode receipt hash contract is unsupported")
    if receipt["qualification_only"] is not True:
        raise common.CodecV2Error("independent decode receipt must remain qualification-only")
    if receipt["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("independent decode receipt cannot be promotion evidence")

    generator = common.exact_object(receipt["generator"], GENERATOR_FIELDS, "receipt.generator")
    common.identifier(generator["generator_id"], "receipt.generator.generator_id")
    common.identifier(
        generator["implementation_family"],
        "receipt.generator.implementation_family",
    )
    common.revision(generator["immutable_revision"], "receipt.generator.immutable_revision")
    common.digest(
        generator["source_archive_sha256"],
        "receipt.generator.source_archive_sha256",
    )
    common.identifier(generator["protocol_id"], "receipt.generator.protocol_id")
    _hash_size(generator["executable"], "receipt.generator.executable")
    _hash_size(generator["recipe"], "receipt.generator.recipe")

    invocation = common.exact_object(
        receipt["invocation"], INVOCATION_FIELDS, "receipt.invocation"
    )
    input_container = common.exact_object(
        invocation["input_container"], INPUT_FIELDS, "receipt.invocation.input_container"
    )
    common.identifier(input_container["artifact_id"], "receipt.invocation.input_container.artifact_id")
    if input_container["role"] not in {
        "candidate-container",
        "expected-container",
        "input-container",
    }:
        raise common.CodecV2Error(
            "receipt input role must identify an input, candidate, or expected container"
        )
    common.digest(input_container["sha256"], "receipt.invocation.input_container.sha256")
    common.integer(
        input_container["size_bytes"],
        "receipt.invocation.input_container.size_bytes",
        1,
        common.MAX_RESULT_BYTES,
    )
    if input_container["media_type"] != "image/avif":
        raise common.CodecV2Error("receipt input container must be image/avif")
    if invocation["environment"] != []:
        raise common.CodecV2Error("receipt invocation environment must be empty")
    if invocation["network_access"] != "forbidden":
        raise common.CodecV2Error("receipt invocation network access must be forbidden")
    if invocation["system_codec_access"] != "forbidden":
        raise common.CodecV2Error("receipt invocation system codec access must be forbidden")
    if invocation["process_isolation"] != "fresh-process":
        raise common.CodecV2Error("receipt invocation must use a fresh process")
    common.integer(
        invocation["timeout_milliseconds"],
        "receipt.invocation.timeout_milliseconds",
        1,
        3_600_000,
    )
    common.integer(
        invocation["address_space_limit_bytes"],
        "receipt.invocation.address_space_limit_bytes",
        1,
        34_359_738_368,
    )
    if common.integer(invocation["worker_limit"], "receipt.invocation.worker_limit", 1, 64) != 1:
        raise common.CodecV2Error("receipt independent decoder worker limit must be 1")
    invocation_payload = dict(invocation)
    invocation_payload.pop("invocation_sha256")
    expected_invocation_hash = common.canonical_digest(
        INVOCATION_CONTRACT, invocation_payload
    )
    if invocation["invocation_sha256"] != expected_invocation_hash:
        raise common.CodecV2Error("receipt independent-decode invocation hash mismatch")

    result = common.exact_object(receipt["result"], RESULT_FIELDS, "receipt.result")
    if result["outcome"] != "decoded-rgba8":
        raise common.CodecV2Error("receipt result outcome is unsupported")
    common.identifier(result["rgba_artifact_id"], "receipt.result.rgba_artifact_id")
    common.digest(result["rgba_sha256"], "receipt.result.rgba_sha256")
    common.integer(
        result["rgba_size_bytes"],
        "receipt.result.rgba_size_bytes",
        1,
        common.MAX_RESULT_BYTES,
    )
    common.identifier(result["alpha_artifact_id"], "receipt.result.alpha_artifact_id")
    common.digest(result["alpha_sha256"], "receipt.result.alpha_sha256")
    common.integer(
        result["alpha_size_bytes"],
        "receipt.result.alpha_size_bytes",
        1,
        common.MAX_RESULT_BYTES,
    )
    facts = common.validate_pixel_facts(
        result["pixel_facts"],
        "receipt.result.pixel_facts",
        expected_contract="oriented-straight-rgba8-v1",
    )
    expected_facts_hash = common.canonical_digest(PIXEL_FACTS_CONTRACT, facts)
    if result["pixel_facts_sha256"] != expected_facts_hash:
        raise common.CodecV2Error("receipt pixel-facts hash mismatch")
    if result["rgba_sha256"] != facts["rgba_sha256"]:
        raise common.CodecV2Error("receipt RGBA hash disagrees with pixel facts")
    if result["alpha_sha256"] != facts["alpha_sha256"]:
        raise common.CodecV2Error("receipt alpha hash disagrees with pixel facts")
    pixels = facts["width"] * facts["height"]
    if result["rgba_size_bytes"] != pixels * 4 or result["alpha_size_bytes"] != pixels:
        raise common.CodecV2Error("receipt output sizes disagree with pixel dimensions")

    timing = common.validate_timing(
        receipt["timing"], "receipt.timing", maximum_ms=3_600_000
    )
    if timing["duration_milliseconds"] > invocation["timeout_milliseconds"]:
        raise common.CodecV2Error(
            "independent decode receipt duration exceeds its invocation timeout"
        )
    exit_facts = common.exact_object(receipt["exit"], EXIT_FIELDS, "receipt.exit")
    if exit_facts != {"kind": "success", "code": 0, "signal": None, "timed_out": False}:
        raise common.CodecV2Error("independent decode receipt must record one successful bounded process")
    if receipt["receipt_sha256"] != receipt_sha256(receipt):
        raise common.CodecV2Error("independent decode receipt self-hash mismatch")
    return receipt


def load_receipt(path: Path) -> dict[str, Any]:
    root = common.AnchoredRoot(path.parent, "independent decode receipt parent")
    data = root.file(path.name).read_verified(
        "independent decode receipt", maximum=common.MAX_JSON_BYTES
    )
    return decode_receipt(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    arguments = parser.parse_args(argv)
    try:
        receipt = load_receipt(arguments.receipt)
        print(
            f"valid {RECEIPT_ID}: generator={receipt['generator']['generator_id']}, "
            "qualification_only=true, promotion_evidence_eligible=false"
        )
    except common.CodecV2Error as error:
        print(f"independent decode receipt validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
