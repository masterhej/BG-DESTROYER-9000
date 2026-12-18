#!/usr/bin/env python3
"""Bounded malformed-input harness for AVIF production-entry qualification.

This qualification-only tool records a content-addressed corpus index and typed
rejection expectations for the production decode entry point. It does not execute
native code, claim sanitizer coverage, or make a promotion decision.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Any

import codec_v2 as common


INDEX_ID = "bgd-avif-production-entry-fuzz-index-v1"
INDEX_FIELDS = {
    "schema_version",
    "index_id",
    "self_hash_contract",
    "index_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "entrypoint",
    "sanitizer_requirements",
    "cases",
    "limitations",
}
CASE_FIELDS = {
    "case_id",
    "category",
    "input_sha256",
    "input_size_bytes",
    "expected_stage",
    "expected_kind",
}


MALFORMED_CASES: tuple[dict[str, Any], ...] = (
    {
        "case_id": "empty-input",
        "category": "empty",
        "payload": b"",
        "expected_stage": "parse",
        "expected_kind": "empty-input",
    },
    {
        "case_id": "truncated-ftyp",
        "category": "truncated-header",
        "payload": b"\x00\x00\x00\x08ftyp",
        "expected_stage": "parse",
        "expected_kind": "truncated-box",
    },
    {
        "case_id": "size-zero-box",
        "category": "invalid-box-size",
        "payload": b"\x00\x00\x00\x00" + b"ftyp" + b"avif" + b"\x00" * 4,
        "expected_stage": "parse",
        "expected_kind": "zero-size-box",
    },
    {
        "case_id": "unknown-top-level",
        "category": "unsupported-layout",
        "payload": b"\x00\x00\x00\x10free" + b"\x00" * 8,
        "expected_stage": "parse",
        "expected_kind": "unsupported-top-level-box",
    },
    {
        "case_id": "oversized-length-claim",
        "category": "resource-limit",
        "payload": b"\x00\x00\x00\x20ftypavif" + b"\x00" * 20,
        "expected_stage": "parse",
        "expected_kind": "claimed-size-exceeds-bound",
    },
    {
        "case_id": "ftyp-avif-no-meta",
        "category": "unsupported-layout",
        "payload": b"\x00\x00\x00\x18ftyp" + b"avif" + b"\x00" * 4 + b"avif" + b"\x00" * 4,
        "expected_stage": "parse",
        "expected_kind": "missing-required-meta",
    },
    {
        "case_id": "child-extends-past-end",
        "category": "truncated-header",
        "payload": b"\x00\x00\x00\x20ftypavif" + b"\x00" * 4 + b"\x00" * 8 + b"\x00\x00\x00\x10mdat",
        "expected_stage": "parse",
        "expected_kind": "truncated-box",
    },
    {
        "case_id": "unsupported-brand",
        "category": "unsupported-brand",
        "payload": b"\x00\x00\x00\x18ftyp" + b"jp2 " + b"\x00" * 4 + b"jp2 " + b"\x00" * 4,
        "expected_stage": "parse",
        "expected_kind": "unsupported-brand",
    },
    {
        "case_id": "metadata-size-claim",
        "category": "metadata-bomb",
        "payload": b"\x00\x00\x00\x18ftyp" + b"avif" + b"\x00" * 4 + b"avif" + b"\x00" * 4 + b"\x00\x00\x00\x10meta",
        "expected_stage": "parse",
        "expected_kind": "metadata-size-exceeds-bound",
    },
    {
        "case_id": "invalid-extent-offset",
        "category": "invalid-offset",
        "payload": (
            b"\x00\x00\x00\x18ftypavif" + b"\x00" * 4 + b"avif" + b"\x00" * 4
            + b"\x00\x00\x00\x14meta" + b"\xff" * 8
        ),
        "expected_stage": "parse",
        "expected_kind": "invalid-item-offset",
    },
)


def index_sha256(index: dict[str, Any]) -> str:
    return common.self_digest(INDEX_ID, index, "index_sha256")


def build_index() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    for entry in MALFORMED_CASES:
        payload = entry["payload"]
        cases.append(
            {
                "case_id": entry["case_id"],
                "category": entry["category"],
                "input_sha256": hashlib.sha256(payload).hexdigest(),
                "input_size_bytes": len(payload),
                "expected_stage": entry["expected_stage"],
                "expected_kind": entry["expected_kind"],
            }
        )
    index_base = {
        "schema_version": 1,
        "index_id": INDEX_ID,
        "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "entrypoint": "bg-pipeline-decode-before-allocation",
        "sanitizer_requirements": [
            "address",
            "undefined",
            "leak",
        ],
        "cases": cases,
        "limitations": [
            "This index does not execute native decode or record sanitizer runs.",
            "Retained regressions require a separate reviewed security-report producer.",
            "No registry promotion bridge is satisfied by this scaffold alone.",
        ],
    }
    return {**index_base, "index_sha256": index_sha256(index_base)}


CORPUS_ID = "bgd-avif-production-entry-fuzz-corpus-v1"
CORPUS_FIELDS = {
    "schema_version",
    "corpus_id",
    "self_hash_contract",
    "corpus_sha256",
    "qualification_only",
    "promotion_evidence_eligible",
    "index_id",
    "index_sha256",
    "cases",
    "limitations",
}
CORPUS_CASE_FIELDS = {
    "case_id",
    "relative_path",
    "input_sha256",
    "input_size_bytes",
    "expected_stage",
    "expected_kind",
}


def corpus_sha256(manifest: dict[str, Any]) -> str:
    return common.self_digest(CORPUS_ID, manifest, "corpus_sha256")


def write_corpus(root: Path) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    cases_dir = root / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for entry in MALFORMED_CASES:
        payload = entry["payload"]
        case_path = cases_dir / f"{entry['case_id']}.bin"
        case_path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        entries.append(
            {
                "case_id": entry["case_id"],
                "relative_path": f"cases/{entry['case_id']}.bin",
                "input_sha256": digest,
                "input_size_bytes": len(payload),
                "expected_stage": entry["expected_stage"],
                "expected_kind": entry["expected_kind"],
            }
        )
    index = build_index()
    manifest_base = {
        "schema_version": 1,
        "corpus_id": CORPUS_ID,
        "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "index_id": INDEX_ID,
        "index_sha256": index["index_sha256"],
        "cases": entries,
        "limitations": [
            "Payload files are qualification-only malformed-input fixtures.",
            "Native execution against the production decode entry point remains outstanding.",
            "Sanitizer-backed runs and retained regressions require a separate reviewed producer.",
        ],
    }
    manifest = {**manifest_base, "corpus_sha256": corpus_sha256(manifest_base)}
    (root / "manifest.json").write_bytes(common.canonical_bytes(manifest))
    (root / "index.json").write_bytes(common.canonical_bytes(index))
    return manifest


def decode_corpus_manifest(data: bytes, *, root: Path) -> dict[str, Any]:
    manifest = common.exact_object(
        common.decode_json(data, "AVIF production-entry fuzz corpus manifest"),
        CORPUS_FIELDS,
        "manifest",
    )
    if manifest["schema_version"] != 1 or manifest["corpus_id"] != CORPUS_ID:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus identity/version is unsupported")
    if manifest["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus hash contract is unsupported")
    if manifest["qualification_only"] is not True:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus must remain qualification-only")
    if manifest["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus cannot be promotion evidence")
    if manifest["index_id"] != INDEX_ID:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus index binding is unsupported")
    canonical_index = build_index()
    decode_index(common.canonical_bytes(canonical_index))
    if manifest["index_sha256"] != canonical_index["index_sha256"]:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus index hash mismatch")
    if not isinstance(manifest["cases"], list) or len(manifest["cases"]) != len(MALFORMED_CASES):
        raise common.CodecV2Error("AVIF production-entry fuzz corpus case count is unsupported")
    for offset, case in enumerate(manifest["cases"]):
        normalized = common.exact_object(case, CORPUS_CASE_FIELDS, f"manifest.cases[{offset}]")
        relative = normalized["relative_path"]
        if not isinstance(relative, str) or ".." in Path(relative).parts:
            raise common.CodecV2Error("AVIF production-entry fuzz corpus case path is unsupported")
        payload_path = root / relative
        payload = payload_path.read_bytes()
        common.digest(normalized["input_sha256"], f"manifest.cases[{offset}].input_sha256")
        if hashlib.sha256(payload).hexdigest() != normalized["input_sha256"]:
            raise common.CodecV2Error(f"AVIF production-entry fuzz corpus payload hash mismatch for {relative}")
        if len(payload) != normalized["input_size_bytes"]:
            raise common.CodecV2Error(f"AVIF production-entry fuzz corpus payload size mismatch for {relative}")
    limitations = manifest["limitations"]
    if not isinstance(limitations, list) or not limitations:
        raise common.CodecV2Error("AVIF production-entry fuzz corpus must record limitations")
    if manifest["corpus_sha256"] != corpus_sha256(manifest):
        raise common.CodecV2Error("AVIF production-entry fuzz corpus self-hash mismatch")
    return manifest


def decode_index(data: bytes) -> dict[str, Any]:
    index = common.exact_object(
        common.decode_json(data, "AVIF production-entry fuzz index"),
        INDEX_FIELDS,
        "index",
    )
    if index["schema_version"] != 1 or index["index_id"] != INDEX_ID:
        raise common.CodecV2Error("AVIF production-entry fuzz index identity/version is unsupported")
    if index["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("AVIF production-entry fuzz index hash contract is unsupported")
    if index["qualification_only"] is not True:
        raise common.CodecV2Error("AVIF production-entry fuzz index must remain qualification-only")
    if index["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("AVIF production-entry fuzz index cannot be promotion evidence")
    if index["entrypoint"] != "bg-pipeline-decode-before-allocation":
        raise common.CodecV2Error("AVIF production-entry fuzz index entrypoint is unsupported")
    sanitizers = index["sanitizer_requirements"]
    if not isinstance(sanitizers, list) or sanitizers != ["address", "undefined", "leak"]:
        raise common.CodecV2Error("AVIF production-entry fuzz index sanitizer requirements are unsupported")
    if not isinstance(index["cases"], list) or not index["cases"]:
        raise common.CodecV2Error("AVIF production-entry fuzz index must contain cases")
    for offset, case in enumerate(index["cases"]):
        normalized = common.exact_object(case, CASE_FIELDS, f"index.cases[{offset}]")
        common.identifier(normalized["case_id"], f"index.cases[{offset}].case_id")
        common.digest(normalized["input_sha256"], f"index.cases[{offset}].input_sha256")
        common.integer(
            normalized["input_size_bytes"],
            f"index.cases[{offset}].input_size_bytes",
            0,
            common.MAX_FILE_BYTES,
        )
    limitations = index["limitations"]
    if not isinstance(limitations, list) or not limitations:
        raise common.CodecV2Error("AVIF production-entry fuzz index must record limitations")
    if index["index_sha256"] != index_sha256(index):
        raise common.CodecV2Error("AVIF production-entry fuzz index self-hash mismatch")
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        type=Path,
        help="optional path to write the canonical index JSON",
    )
    parser.add_argument(
        "--validate",
        type=Path,
        help="validate an existing index file",
    )
    parser.add_argument(
        "--write-corpus",
        type=Path,
        help="write indexed malformed payloads and a corpus manifest under this directory",
    )
    parser.add_argument(
        "--validate-corpus",
        type=Path,
        help="validate an on-disk malformed-input corpus directory",
    )
    arguments = parser.parse_args(argv)
    try:
        if arguments.validate_corpus is not None:
            manifest_path = arguments.validate_corpus / "manifest.json"
            manifest = decode_corpus_manifest(manifest_path.read_bytes(), root=arguments.validate_corpus)
            print(
                f"valid {CORPUS_ID}: cases={len(manifest['cases'])}, "
                "promotion_evidence_eligible=false"
            )
            return 0
        if arguments.write_corpus is not None:
            manifest = write_corpus(arguments.write_corpus)
            print(
                f"wrote {CORPUS_ID}: cases={len(manifest['cases'])}, "
                f"corpus_sha256={manifest['corpus_sha256']}"
            )
            return 0
        if arguments.validate is not None:
            data = arguments.validate.read_bytes()
            index = decode_index(data)
            print(
                f"valid {INDEX_ID}: cases={len(index['cases'])}, "
                "promotion_evidence_eligible=false"
            )
            return 0
        index = build_index()
        encoded = common.canonical_bytes(index)
        if arguments.write is not None:
            arguments.write.write_bytes(encoded)
        elif arguments.write_corpus is None:
            print(encoded.decode("utf-8"))
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF production-entry fuzz index failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
