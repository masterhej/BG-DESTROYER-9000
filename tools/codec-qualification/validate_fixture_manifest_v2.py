#!/usr/bin/env python3
"""Validate candidate-agnostic codec fixture definitions v2.

V2 adds typed case requests plus a parsed independent-decode receipt that binds
an accepted AVIF encode reference container to its exact raw output planes.
Fixture definitions remain external, diagnostic, and non-promotional.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

import codec_v2 as common
import validate_independent_decode_receipt_v2 as receipt_validator


MANIFEST_ID = "bgd-codec-fixtures-v2"
ROOT_CONTRACT = "bgd-codec-fixture-artifact-root-v2"
REQUEST_CONTRACT = "bgd-codec-case-execution-request-v2"
COVERAGE_CONTRACT_ID = "bgd-codec-fixture-coverage-v2"
MAX_FIXTURE_BOUND_FILES = 12_000
MAX_FIXTURE_BOUND_BYTES = 8 * 1024 * 1024 * 1024

GATES = ("avif-decode", "avif-encode", "heif-decode")
STATUS_KEYS = {"avif_decode", "avif_encode", "heif_decode"}
GATE_TO_STATUS = {
    "avif-decode": "avif_decode",
    "avif-encode": "avif_encode",
    "heif-decode": "heif_decode",
}
DEFINITION_STATUSES = {
    "incomplete",
    "blocked-legal",
    "definition-rejected",
}
DEFINITION_COMPLETION_BLOCKER = "semantic-fixture-attestation-contract-pending"
SEMVER = re.compile(
    r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-(?:(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
PLACEHOLDER = re.compile(r"\b(?:example|placeholder|tbd|todo|unknown)\b", re.I)
IMMUTABLE_COVERAGE = {
    "avif-decode": {
        "accepted": [
            "clap-before-orientation",
            "hidden-rgb-alpha-zero",
            "icc-cicp-precedence",
            "irot-and-imir",
            "portrait-landscape-square",
            "still-rgb8",
            "still-rgba8-premultiplied",
            "still-rgba8-straight",
            "yuv-range-and-matrix",
        ],
        "rejected": [
            "declared-resource-limit",
            "gain-map",
            "grid-derived-image",
            "image-sequence",
            "invalid-extent-or-item-graph",
            "sample-transform",
            "truncated-or-malformed",
            "unsupported-bit-depth-or-hdr",
            "unsupported-brand-or-codec",
        ],
    },
    "avif-encode": {
        "accepted": [
            "deterministic-bounded-workers",
            "hidden-rgb-alpha-zero",
            "quality-100-lossy",
            "rgb8-quality-range",
            "rgba8-soft-alpha-exact",
            "yuv444-full-range",
        ],
        "rejected": [
            "alpha-quality-not-100",
            "dimension-pixel-allocation-limit",
            "quality-out-of-range",
            "unsupported-bit-depth-or-chroma",
            "worker-limit",
        ],
    },
    "heif-decode": {
        "accepted": [
            "hidden-rgb-alpha-zero",
            "icc-cicp-precedence",
            "irot-imir-clap",
            "portrait-landscape-square",
            "still-hevc-rgb8",
            "still-hevc-rgba8-premultiplied",
            "still-hevc-rgba8-straight",
            "yuv-range-and-matrix",
        ],
        "rejected": [
            "declared-resource-limit",
            "gain-map",
            "grid-derived-image",
            "image-sequence",
            "invalid-extent-or-item-graph",
            "non-hevc-codec",
            "sample-transform",
            "truncated-or-malformed",
            "unsupported-bit-depth-or-hdr",
            "unsupported-brand",
        ],
    },
}

MANIFEST_FIELDS = {
    "schema_version",
    "manifest_id",
    "qualification_only",
    "media_storage",
    "execution_evidence_separate",
    "fixture_status",
    "coverage_contract_id",
    "coverage_contract_sha256",
    "coverage_contract",
    "coverage",
    "generators",
    "licenses",
    "artifacts",
    "cases",
}
LICENSE_FIELDS = {
    "license_id",
    "spdx",
    "distribution",
    "review_status",
    "reviewer_name",
    "review_date",
    "evidence",
}
GENERATOR_FIELDS = {
    "generator_id",
    "role",
    "name",
    "version",
    "implementation_family",
    "independent_of_candidate",
    "immutable_revision",
    "source_archive",
    "executable",
    "recipe",
    "protocol_id",
    "license_id",
}
HASH_SIZE_FIELDS = {"sha256", "size_bytes"}
ARTIFACT_FIELDS = {
    "artifact_id",
    "role",
    "path",
    "sha256",
    "size_bytes",
    "media_type",
    "generator_id",
    "license_id",
}
CASE_FIELDS = {
    "case_id",
    "gate",
    "disposition",
    "semantic_classes",
    "input_artifact_id",
    "execution_request",
    "execution_request_sha256",
    "input_pixel_facts",
    "expected",
}
REQUEST_FIELDS = {"contract_id", "entrypoint", "input_artifact_id", "decode", "encode"}
DECODE_REQUEST_FIELDS = {"apply_container_transforms"}
ENCODE_REQUEST_FIELDS = {
    "width",
    "height",
    "color_quality",
    "alpha_quality",
    "bit_depth",
    "chroma",
    "range",
    "alpha_mode",
    "speed",
    "worker_limit",
    "metadata_policy",
}
EXPECTED_FIELDS = {
    "outcome",
    "reference_generator_id",
    "container_artifact_id",
    "rgba_artifact_id",
    "alpha_artifact_id",
    "independent_decode_receipt_artifact_id",
    "pixel_facts",
    "comparison",
    "rejection",
}
COMPARISON_FIELDS = {
    "mode",
    "dimensions",
    "alpha",
    "max_rgb_channel_delta",
    "max_rgb_absolute_error_sum",
}
REJECTION_FIELDS = {"error_code", "stage", "full_decode_started", "partial_output_created"}
COVERAGE_GROUP_FIELDS = {"accepted", "rejected"}
COVERAGE_OBSERVED_FIELDS = {"case_ids", "accepted", "rejected", "complete"}

ARTIFACT_ROLES = {
    "input-container",
    "input-rgba",
    "expected-container",
    "expected-rgba",
    "expected-alpha",
    "independent-decode-receipt",
}
MEDIA_TYPES = {
    "image/avif",
    "application/x-bgd-rgba8",
    "application/x-bgd-alpha8",
    "application/vnd.bgd.independent-decode-receipt+json",
}


class FixtureV2Error(common.CodecV2Error):
    """Raised when a v2 fixture manifest fails."""


def request_sha256(request: dict[str, Any]) -> str:
    return common.canonical_digest(REQUEST_CONTRACT, request)


def coverage_contract_sha256(value: dict[str, Any]) -> str:
    return common.canonical_digest(COVERAGE_CONTRACT_ID, value)


def artifact_root_sha256(manifest: dict[str, Any]) -> str:
    bindings: dict[str, tuple[str, int]] = {}

    def add(binding: dict[str, Any]) -> None:
        identity = (binding["sha256"], binding["size_bytes"])
        previous = bindings.setdefault(binding["path"], identity)
        if previous != identity:
            raise FixtureV2Error(f"fixture path {binding['path']!r} has conflicting identities")

    for license_record in manifest["licenses"]:
        add(license_record["evidence"])
    for generator in manifest["generators"]:
        add(generator["source_archive"])
        add(generator["executable"])
        add(generator["recipe"])
    for artifact in manifest["artifacts"]:
        add(artifact)
    files = [
        {"path": path, "sha256": identity[0], "size_bytes": identity[1]}
        for path, identity in sorted(bindings.items())
    ]
    return common.canonical_digest(ROOT_CONTRACT, files)


def _hash_size(value: Any, label: str) -> dict[str, Any]:
    result = common.exact_object(value, HASH_SIZE_FIELDS, label)
    common.digest(result["sha256"], f"{label}.sha256")
    common.integer(result["size_bytes"], f"{label}.size_bytes", 1, common.MAX_FILE_BYTES)
    return result


def _validate_license(
    value: Any,
    index: int,
    root: common.AnchoredRoot,
    paths: dict[str, tuple[str, int]],
) -> tuple[str, bool]:
    label = f"licenses[{index}]"
    record = common.exact_object(value, LICENSE_FIELDS, label)
    license_id = common.identifier(record["license_id"], f"{label}.license_id")
    common.text(record["spdx"], f"{label}.spdx", maximum=128)
    if record["distribution"] not in {"redistributable", "restricted", "pending"}:
        raise FixtureV2Error(f"{label}.distribution is unsupported")
    if record["review_status"] not in {"approved", "rejected", "pending"}:
        raise FixtureV2Error(f"{label}.review_status is unsupported")
    review_status = record["review_status"]
    if review_status in {"approved", "rejected"}:
        reviewer = common.text(
            record["reviewer_name"],
            f"{label}.reviewer_name",
            minimum=5,
            maximum=256,
        )
        if len(reviewer.split()) < 2 or PLACEHOLDER.search(reviewer):
            raise FixtureV2Error(f"{label}.reviewer_name must name an individual")
        review_date = common.text(record["review_date"], f"{label}.review_date", maximum=10)
        try:
            parsed_date = date.fromisoformat(review_date)
        except ValueError as error:
            raise FixtureV2Error(
                f"{label}.review_date must be a real nonfuture YYYY-MM-DD date"
            ) from error
        if parsed_date.isoformat() != review_date or parsed_date > date.today():
            raise FixtureV2Error(
                f"{label}.review_date must be a real nonfuture YYYY-MM-DD date"
            )
    elif record["reviewer_name"] is not None or record["review_date"] is not None:
        raise FixtureV2Error(f"{label} pending review must not claim a reviewer or date")
    approved = record["distribution"] == "redistributable" and review_status == "approved"
    if review_status == "approved" and not approved:
        raise FixtureV2Error(f"{label} cannot approve non-redistributable media")
    common.validate_file_binding(record["evidence"], f"{label}.evidence", root, paths, maximum=common.MAX_JSON_BYTES)
    return license_id, approved


def _validate_generator(
    value: Any,
    index: int,
    root: common.AnchoredRoot,
    paths: dict[str, tuple[str, int]],
) -> tuple[str, dict[str, Any]]:
    label = f"generators[{index}]"
    generator = common.exact_object(value, GENERATOR_FIELDS, label)
    generator_id = common.identifier(generator["generator_id"], f"{label}.generator_id")
    if generator["role"] not in {
        "input-container-generator",
        "input-raster-generator",
        "independent-reference",
        "malformed-mutator",
    }:
        raise FixtureV2Error(f"{label}.role is unsupported")
    name = common.text(generator["name"], f"{label}.name", minimum=3, maximum=256)
    if PLACEHOLDER.search(name):
        raise FixtureV2Error(f"{label}.name must not be placeholder text")
    version = common.text(generator["version"], f"{label}.version", maximum=128)
    if not SEMVER.fullmatch(version):
        raise FixtureV2Error(f"{label}.version must be SemVer")
    common.identifier(generator["implementation_family"], f"{label}.implementation_family")
    common.boolean(generator["independent_of_candidate"], f"{label}.independent_of_candidate")
    common.revision(generator["immutable_revision"], f"{label}.immutable_revision")
    common.validate_file_binding(
        generator["source_archive"], f"{label}.source_archive", root, paths
    )
    common.validate_file_binding(generator["executable"], f"{label}.executable", root, paths)
    common.validate_file_binding(generator["recipe"], f"{label}.recipe", root, paths, maximum=common.MAX_JSON_BYTES)
    protocol = generator["protocol_id"]
    if generator["role"] == "independent-reference":
        if not generator["independent_of_candidate"]:
            raise FixtureV2Error(f"{label} independent reference must declare independence")
        common.identifier(protocol, f"{label}.protocol_id")
    elif protocol is not None:
        raise FixtureV2Error(f"{label}.protocol_id is reserved for independent references")
    common.identifier(generator["license_id"], f"{label}.license_id")
    return generator_id, generator


def _validate_artifact(
    value: Any,
    index: int,
    root: common.AnchoredRoot,
    paths: dict[str, tuple[str, int]],
) -> tuple[str, dict[str, Any], common.AnchoredFile]:
    label = f"artifacts[{index}]"
    artifact = common.exact_object(value, ARTIFACT_FIELDS, label)
    artifact_id = common.identifier(artifact["artifact_id"], f"{label}.artifact_id")
    if artifact["role"] not in ARTIFACT_ROLES:
        raise FixtureV2Error(f"{label}.role is unsupported")
    if artifact["media_type"] not in MEDIA_TYPES:
        raise FixtureV2Error(f"{label}.media_type is unsupported")
    expected_media = {
        "input-rgba": "application/x-bgd-rgba8",
        "expected-rgba": "application/x-bgd-rgba8",
        "expected-alpha": "application/x-bgd-alpha8",
        "expected-container": "image/avif",
        "independent-decode-receipt": "application/vnd.bgd.independent-decode-receipt+json",
    }
    if artifact["role"] in expected_media and artifact["media_type"] != expected_media[artifact["role"]]:
        raise FixtureV2Error(f"{label} role/media type mismatch")
    binding, path = common.validate_file_binding(
        {key: artifact[key] for key in common.FILE_BINDING_FIELDS},
        label,
        root,
        paths,
        maximum=common.MAX_FILE_BYTES,
    )
    artifact["path"] = binding["path"]
    common.identifier(artifact["generator_id"], f"{label}.generator_id")
    common.identifier(artifact["license_id"], f"{label}.license_id")
    return artifact_id, artifact, path


def _validate_execution_request(value: Any, label: str, gate: str) -> dict[str, Any]:
    request = common.exact_object(value, REQUEST_FIELDS, label)
    if request["contract_id"] != REQUEST_CONTRACT:
        raise FixtureV2Error(f"{label}.contract_id is unsupported")
    common.identifier(request["input_artifact_id"], f"{label}.input_artifact_id")
    expected_entrypoint = "candidate-encode" if gate == "avif-encode" else "candidate-decode"
    if request["entrypoint"] != expected_entrypoint:
        raise FixtureV2Error(f"{label}.entrypoint disagrees with the fixture gate")
    if expected_entrypoint == "candidate-decode":
        if request["encode"] is not None:
            raise FixtureV2Error(f"{label}.encode must be null for decode")
        decode = common.exact_object(request["decode"], DECODE_REQUEST_FIELDS, f"{label}.decode")
        if decode["apply_container_transforms"] is not True:
            raise FixtureV2Error(f"{label} must apply container transforms exactly once")
    else:
        if request["decode"] is not None:
            raise FixtureV2Error(f"{label}.decode must be null for encode")
        encode = common.exact_object(request["encode"], ENCODE_REQUEST_FIELDS, f"{label}.encode")
        common.integer(encode["width"], f"{label}.encode.width", 0, 4_294_967_295)
        common.integer(encode["height"], f"{label}.encode.height", 0, 4_294_967_295)
        for key in ("color_quality", "alpha_quality", "bit_depth", "speed", "worker_limit"):
            common.integer(encode[key], f"{label}.encode.{key}", -2_147_483_648, 2_147_483_647)
        if encode["chroma"] not in {"monochrome", "yuv420", "yuv422", "yuv444", "unsupported"}:
            raise FixtureV2Error(f"{label}.encode.chroma is unsupported")
        if encode["range"] not in {"full", "limited", "unsupported"}:
            raise FixtureV2Error(f"{label}.encode.range is unsupported")
        if encode["alpha_mode"] not in {
            "straight-unassociated-dirty",
            "premultiplied",
            "unsupported",
        }:
            raise FixtureV2Error(f"{label}.encode.alpha_mode is unsupported")
        if encode["metadata_policy"] not in {"strip", "preserve", "unsupported"}:
            raise FixtureV2Error(f"{label}.encode.metadata_policy is unsupported")
    return request


def _encode_request_supported(request: dict[str, Any]) -> bool:
    encode = request["encode"]
    width = encode["width"]
    height = encode["height"]
    pixels = width * height
    return (
        1 <= width <= 16_384
        and 1 <= height <= 16_384
        and pixels <= 64_000_000
        and 1 <= encode["color_quality"] <= 100
        and encode["alpha_quality"] == 100
        and encode["bit_depth"] == 8
        and encode["chroma"] == "yuv444"
        and encode["range"] == "full"
        and encode["alpha_mode"] == "straight-unassociated-dirty"
        and encode["speed"] == 10
        and encode["worker_limit"] == 1
        and encode["metadata_policy"] == "strip"
    )


def _validate_comparison(value: Any, label: str, pixels: int) -> dict[str, Any]:
    comparison = common.exact_object(value, COMPARISON_FIELDS, label)
    if comparison["mode"] not in {"exact-rgba8", "bounded-rgb8-exact-alpha"}:
        raise FixtureV2Error(f"{label}.mode is unsupported")
    if comparison["dimensions"] != "exact" or comparison["alpha"] != "exact":
        raise FixtureV2Error(f"{label} dimensions and alpha must be exact")
    common.integer(comparison["max_rgb_channel_delta"], f"{label}.max_rgb_channel_delta", 0, 255)
    common.integer(
        comparison["max_rgb_absolute_error_sum"],
        f"{label}.max_rgb_absolute_error_sum",
        0,
        pixels * 3 * 255,
    )
    if comparison["mode"] == "exact-rgba8" and (
        comparison["max_rgb_channel_delta"] != 0
        or comparison["max_rgb_absolute_error_sum"] != 0
    ):
        raise FixtureV2Error(f"{label} exact mode must use zero RGB tolerances")
    return comparison


def _validate_rejection(
    value: Any,
    label: str,
    gate: str,
    semantic_classes: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    rejection = common.exact_object(value, REJECTION_FIELDS, label)
    common.identifier(rejection["error_code"], f"{label}.error_code")
    if rejection["stage"] not in {"container-probe", "decode", "encode-options", "encode"}:
        raise FixtureV2Error(f"{label}.stage is unsupported")
    allowed_stages = (
        {"encode-options", "encode"}
        if gate == "avif-encode"
        else {"container-probe", "decode"}
    )
    if rejection["stage"] not in allowed_stages:
        raise FixtureV2Error(f"{label}.stage disagrees with the case entrypoint")
    full_decode_started = common.boolean(
        rejection["full_decode_started"], f"{label}.full_decode_started"
    )
    if rejection["partial_output_created"] is not False:
        raise FixtureV2Error(f"{label} rejection must not create partial output")
    if gate == "avif-encode" and full_decode_started:
        raise FixtureV2Error(f"{label} encoder rejection cannot claim a full decode")
    if rejection["stage"] == "container-probe" and full_decode_started:
        raise FixtureV2Error(
            f"{label} container-probe rejection cannot claim a full decode"
        )
    if full_decode_started and not (
        rejection["stage"] == "decode"
        and "truncated-or-malformed" in semantic_classes
    ):
        raise FixtureV2Error(
            f"{label} unsupported/resource case must reject before full decode"
        )
    return rejection


def _require_structurally_disjoint_generators(
    *,
    independent_decoder: dict[str, Any],
    container_generator: dict[str, Any],
    label: str,
    counterpart: str,
) -> None:
    decoder_material_hashes = {
        independent_decoder["source_archive"]["sha256"],
        independent_decoder["executable"]["sha256"],
        independent_decoder["recipe"]["sha256"],
    }
    container_material_hashes = {
        container_generator["source_archive"]["sha256"],
        container_generator["executable"]["sha256"],
        container_generator["recipe"]["sha256"],
    }
    if (
        independent_decoder["implementation_family"]
        == container_generator["implementation_family"]
        or independent_decoder["immutable_revision"]
        == container_generator["immutable_revision"]
        or not decoder_material_hashes.isdisjoint(container_material_hashes)
    ):
        raise FixtureV2Error(
            f"{label} independent decoder is not structurally disjoint "
            f"from the {counterpart}"
        )


def _binding_without_role(artifact: dict[str, Any]) -> dict[str, Any]:
    return {key: artifact[key] for key in common.FILE_BINDING_FIELDS}


def _receipt_cross_binding(
    *,
    case_label: str,
    receipt: dict[str, Any],
    generator: dict[str, Any],
    container: dict[str, Any],
    container_role: str,
    rgba: dict[str, Any],
    alpha: dict[str, Any],
    pixel_facts: dict[str, Any],
) -> None:
    receipt_generator = receipt["generator"]
    if receipt_generator["generator_id"] != generator["generator_id"]:
        raise FixtureV2Error(f"{case_label} receipt generator ID drift")
    if receipt_generator["implementation_family"] != generator["implementation_family"]:
        raise FixtureV2Error(f"{case_label} receipt implementation-family drift")
    if receipt_generator["immutable_revision"] != generator["immutable_revision"]:
        raise FixtureV2Error(f"{case_label} receipt immutable-revision drift")
    if receipt_generator["source_archive_sha256"] != generator["source_archive"]["sha256"]:
        raise FixtureV2Error(f"{case_label} receipt source-archive drift")
    if receipt_generator["protocol_id"] != generator["protocol_id"]:
        raise FixtureV2Error(f"{case_label} receipt protocol drift")
    for key in ("executable", "recipe"):
        expected = {
            "sha256": generator[key]["sha256"],
            "size_bytes": generator[key]["size_bytes"],
        }
        if receipt_generator[key] != expected:
            raise FixtureV2Error(f"{case_label} receipt {key} identity drift")
    receipt_input = receipt["invocation"]["input_container"]
    if receipt_input != {
        "artifact_id": container["artifact_id"],
        "role": container_role,
        "sha256": container["sha256"],
        "size_bytes": container["size_bytes"],
        "media_type": "image/avif",
    }:
        raise FixtureV2Error(f"{case_label} receipt does not consume the exact expected container")
    result = receipt["result"]
    if (
        result["rgba_artifact_id"] != rgba["artifact_id"]
        or result["rgba_sha256"] != rgba["sha256"]
        or result["rgba_size_bytes"] != rgba["size_bytes"]
        or result["alpha_artifact_id"] != alpha["artifact_id"]
        or result["alpha_sha256"] != alpha["sha256"]
        or result["alpha_size_bytes"] != alpha["size_bytes"]
        or result["pixel_facts"] != pixel_facts
        or result["pixel_facts_sha256"]
        != common.canonical_digest(receipt_validator.PIXEL_FACTS_CONTRACT, pixel_facts)
    ):
        raise FixtureV2Error(f"{case_label} receipt output-plane/pixel-facts identity drift")


class FixtureContext:
    def __init__(
        self,
        *,
        manifest: dict[str, Any],
        artifact_root: common.AnchoredRoot,
        artifacts: dict[str, dict[str, Any]],
        artifact_paths: dict[str, common.AnchoredFile],
        generators: dict[str, dict[str, Any]],
        cases: dict[str, dict[str, Any]],
    ) -> None:
        self.manifest = manifest
        self.artifact_root = artifact_root
        self.artifacts = artifacts
        self.artifact_paths = artifact_paths
        self.generators = generators
        self.cases = cases
        self.artifact_root_sha256 = artifact_root_sha256(manifest)


def decode_manifest(data: bytes, *, artifact_root: Path | common.AnchoredRoot) -> FixtureContext:
    manifest = common.exact_object(
        common.decode_json(data, "fixture manifest v2"),
        MANIFEST_FIELDS,
        "manifest",
    )
    if manifest["schema_version"] != 2 or manifest["manifest_id"] != MANIFEST_ID:
        raise FixtureV2Error("fixture manifest v2 identity/version is unsupported")
    if manifest["qualification_only"] is not True:
        raise FixtureV2Error("fixture manifest v2 must remain qualification-only")
    if manifest["media_storage"] != "external-cache-only":
        raise FixtureV2Error("fixture media must remain external-cache-only")
    if manifest["execution_evidence_separate"] is not True:
        raise FixtureV2Error("fixture definitions must remain separate from execution evidence")
    root = (
        artifact_root
        if isinstance(artifact_root, common.AnchoredRoot)
        else common.AnchoredRoot(artifact_root, "fixture artifact root")
    )

    budget_bindings: list[tuple[Any, str, int]] = []
    if isinstance(manifest["licenses"], list):
        for index, raw_license in enumerate(manifest["licenses"]):
            license_record = common.exact_object(
                raw_license, LICENSE_FIELDS, f"licenses[{index}]"
            )
            budget_bindings.append(
                (license_record["evidence"], f"licenses[{index}].evidence", common.MAX_JSON_BYTES)
            )
    if isinstance(manifest["generators"], list):
        for index, raw_generator in enumerate(manifest["generators"]):
            generator = common.exact_object(
                raw_generator, GENERATOR_FIELDS, f"generators[{index}]"
            )
            for field, maximum in (
                ("source_archive", common.MAX_FILE_BYTES),
                ("executable", common.MAX_FILE_BYTES),
                ("recipe", common.MAX_JSON_BYTES),
            ):
                budget_bindings.append(
                    (generator[field], f"generators[{index}].{field}", maximum)
                )
    if isinstance(manifest["artifacts"], list):
        for index, raw_artifact in enumerate(manifest["artifacts"]):
            artifact = common.exact_object(
                raw_artifact, ARTIFACT_FIELDS, f"artifacts[{index}]"
            )
            budget_bindings.append(
                (
                    {key: artifact[key] for key in common.FILE_BINDING_FIELDS},
                    f"artifacts[{index}]",
                    common.MAX_FILE_BYTES,
                )
            )
    common.preflight_binding_budget(
        budget_bindings,
        label="fixture artifact corpus",
        maximum_unique_files=MAX_FIXTURE_BOUND_FILES,
        maximum_total_bytes=MAX_FIXTURE_BOUND_BYTES,
    )

    status = common.exact_object(manifest["fixture_status"], STATUS_KEYS, "fixture_status")
    for key, value in status.items():
        if value == "definition-complete":
            raise FixtureV2Error(
                "fixture v2 cannot claim definition-complete while "
                f"{DEFINITION_COMPLETION_BLOCKER}"
            )
        if value not in DEFINITION_STATUSES:
            raise FixtureV2Error(f"fixture_status.{key} is unsupported")
        if key != "heif_decode" and value == "blocked-legal":
            raise FixtureV2Error("blocked-legal is reserved for HEIC/HEIF")
    if status["heif_decode"] != "blocked-legal":
        raise FixtureV2Error(
            "fixture v2 keeps HEIC/HEIF blocked-legal until a reviewed successor"
        )

    coverage_contract = common.exact_object(
        manifest["coverage_contract"], set(GATES), "coverage_contract"
    )
    if manifest["coverage_contract_id"] != COVERAGE_CONTRACT_ID:
        raise FixtureV2Error("fixture coverage-contract identity is unsupported")
    if manifest["coverage_contract_sha256"] != coverage_contract_sha256(
        coverage_contract
    ):
        raise FixtureV2Error("fixture coverage-contract hash mismatch")
    normalized_contract: dict[str, dict[str, list[str]]] = {}
    for gate in GATES:
        group = common.exact_object(
            coverage_contract[gate], COVERAGE_GROUP_FIELDS, f"coverage_contract.{gate}"
        )
        normalized_contract[gate] = {
            "accepted": common.sorted_ids(group["accepted"], f"coverage_contract.{gate}.accepted"),
            "rejected": common.sorted_ids(group["rejected"], f"coverage_contract.{gate}.rejected"),
        }
    if normalized_contract != IMMUTABLE_COVERAGE:
        raise FixtureV2Error(
            "coverage_contract must match the immutable v2 semantic-class matrix"
        )

    paths: dict[str, tuple[str, int]] = {}
    licenses: dict[str, bool] = {}
    if not isinstance(manifest["licenses"], list) or len(manifest["licenses"]) > 128:
        raise FixtureV2Error("licenses must be a bounded array")
    for index, raw_license in enumerate(manifest["licenses"]):
        license_id, approved = _validate_license(raw_license, index, root, paths)
        if license_id in licenses:
            raise FixtureV2Error(f"duplicate license_id {license_id!r}")
        licenses[license_id] = approved
    if list(licenses) != sorted(licenses):
        raise FixtureV2Error("licenses must be sorted by license_id")

    generators: dict[str, dict[str, Any]] = {}
    if not isinstance(manifest["generators"], list) or len(manifest["generators"]) > 128:
        raise FixtureV2Error("generators must be a bounded array")
    for index, raw_generator in enumerate(manifest["generators"]):
        generator_id, generator = _validate_generator(raw_generator, index, root, paths)
        if generator_id in generators:
            raise FixtureV2Error(f"duplicate generator_id {generator_id!r}")
        if generator["license_id"] not in licenses or not licenses[generator["license_id"]]:
            raise FixtureV2Error(f"generator {generator_id!r} lacks approved named-human license evidence")
        generators[generator_id] = generator
    if list(generators) != sorted(generators):
        raise FixtureV2Error("generators must be sorted by generator_id")

    artifacts: dict[str, dict[str, Any]] = {}
    artifact_paths: dict[str, common.AnchoredFile] = {}
    if not isinstance(manifest["artifacts"], list) or len(manifest["artifacts"]) > 10_000:
        raise FixtureV2Error("artifacts must be a bounded array")
    for index, raw_artifact in enumerate(manifest["artifacts"]):
        artifact_id, artifact, path = _validate_artifact(raw_artifact, index, root, paths)
        if artifact_id in artifacts:
            raise FixtureV2Error(f"duplicate artifact_id {artifact_id!r}")
        if artifact["generator_id"] not in generators:
            raise FixtureV2Error(f"artifact {artifact_id!r} references an unknown generator")
        if artifact["license_id"] not in licenses or not licenses[artifact["license_id"]]:
            raise FixtureV2Error(f"artifact {artifact_id!r} lacks approved named-human license evidence")
        artifacts[artifact_id] = artifact
        artifact_paths[artifact_id] = path
    if list(artifacts) != sorted(artifacts):
        raise FixtureV2Error("artifacts must be sorted by artifact_id")

    observed = {
        gate: {"case_ids": [], "accepted": set(), "rejected": set()}
        for gate in GATES
    }
    cases: dict[str, dict[str, Any]] = {}
    if not isinstance(manifest["cases"], list) or len(manifest["cases"]) > common.MAX_CASES:
        raise FixtureV2Error("cases must be a bounded array")
    for index, raw_case in enumerate(manifest["cases"]):
        label = f"cases[{index}]"
        case = common.exact_object(raw_case, CASE_FIELDS, label)
        case_id = common.identifier(case["case_id"], f"{label}.case_id")
        if case_id in cases:
            raise FixtureV2Error(f"duplicate case_id {case_id!r}")
        gate = case["gate"]
        if gate not in GATES:
            raise FixtureV2Error(f"{label}.gate is unsupported")
        if gate == "heif-decode":
            raise FixtureV2Error(
                f"{label} HEIC/HEIF cases remain blocked from fixture v2"
            )
        disposition = case["disposition"]
        if disposition not in {"accepted", "rejected"}:
            raise FixtureV2Error(f"{label}.disposition is unsupported")
        semantic_classes = common.sorted_ids(
            case["semantic_classes"], f"{label}.semantic_classes", minimum=1, maximum=16
        )
        if not set(semantic_classes).issubset(normalized_contract[gate][disposition]):
            raise FixtureV2Error(f"{label} semantic class is outside the declared coverage contract")
        input_id = common.identifier(case["input_artifact_id"], f"{label}.input_artifact_id")
        if input_id not in artifacts:
            raise FixtureV2Error(f"{label} references an unknown input artifact")
        input_artifact = artifacts[input_id]
        expected_input_role = "input-rgba" if gate == "avif-encode" else "input-container"
        if input_artifact["role"] != expected_input_role:
            raise FixtureV2Error(f"{label} input artifact role disagrees with the gate")
        input_generator = generators[input_artifact["generator_id"]]
        expected_generator_roles = (
            {"input-raster-generator"}
            if gate == "avif-encode"
            else {"input-container-generator", "malformed-mutator"}
        )
        if input_generator["role"] not in expected_generator_roles:
            raise FixtureV2Error(f"{label} input artifact has the wrong generator role")
        if gate == "avif-decode" and input_artifact["media_type"] != "image/avif":
            raise FixtureV2Error(f"{label} AVIF decode input must use image/avif")
        request = _validate_execution_request(case["execution_request"], f"{label}.execution_request", gate)
        if request["input_artifact_id"] != input_id:
            raise FixtureV2Error(f"{label} request input does not match the case input")
        if case["execution_request_sha256"] != request_sha256(request):
            raise FixtureV2Error(f"{label} execution-request hash mismatch")

        expected = common.exact_object(case["expected"], EXPECTED_FIELDS, f"{label}.expected")
        if disposition == "accepted":
            required_outcome = (
                "encoded-container-and-independent-rgba8"
                if gate == "avif-encode"
                else "decoded-rgba8"
            )
            if expected["outcome"] != required_outcome or expected["rejection"] is not None:
                raise FixtureV2Error(f"{label} accepted expectation disagrees with its gate")
            reference_id = common.identifier(
                expected["reference_generator_id"], f"{label}.expected.reference_generator_id"
            )
            if reference_id not in generators:
                raise FixtureV2Error(f"{label} references an unknown independent generator")
            reference_generator = generators[reference_id]
            if reference_generator["role"] != "independent-reference" or not reference_generator["independent_of_candidate"]:
                raise FixtureV2Error(f"{label} accepted result requires an independent reference")
            if gate == "avif-encode":
                if (
                    reference_generator["implementation_family"]
                    == input_generator["implementation_family"]
                ):
                    raise FixtureV2Error(
                        f"{label} input and reference implementation families must differ"
                    )
            else:
                _require_structurally_disjoint_generators(
                    independent_decoder=reference_generator,
                    container_generator=input_generator,
                    label=label,
                    counterpart="accepted input-container generator",
                )
            for key, role in (("rgba_artifact_id", "expected-rgba"), ("alpha_artifact_id", "expected-alpha")):
                artifact_id = common.identifier(expected[key], f"{label}.expected.{key}")
                if artifact_id not in artifacts or artifacts[artifact_id]["role"] != role:
                    raise FixtureV2Error(f"{label}.expected.{key} has the wrong artifact role")
                if artifacts[artifact_id]["generator_id"] != reference_id:
                    raise FixtureV2Error(f"{label}.expected.{key} was not produced by the independent reference")
            facts = common.validate_pixel_facts(
                expected["pixel_facts"],
                f"{label}.expected.pixel_facts",
                expected_contract="oriented-straight-rgba8-v1",
            )
            comparison = _validate_comparison(
                expected["comparison"],
                f"{label}.expected.comparison",
                facts["width"] * facts["height"],
            )
            if (
                "quality-100-lossy" in semantic_classes
                and comparison["mode"] != "bounded-rgb8-exact-alpha"
            ):
                raise FixtureV2Error(
                    f"{label} quality-100-lossy must use bounded RGB comparison"
                )
            if (
                "quality-100-lossy" in semantic_classes
                and request["encode"]["color_quality"] != 100
            ):
                raise FixtureV2Error(
                    f"{label} quality-100-lossy must exercise color quality 100"
                )
            rgba = artifacts[expected["rgba_artifact_id"]]
            alpha = artifacts[expected["alpha_artifact_id"]]
            common.verify_raw_pixel_facts(
                artifact_paths[rgba["artifact_id"]],
                artifact_paths[alpha["artifact_id"]],
                _binding_without_role(rgba),
                _binding_without_role(alpha),
                facts,
                f"{label} expected reference",
                maximum=common.MAX_FILE_BYTES,
            )
            if (
                gate == "avif-decode"
                and "hidden-rgb-alpha-zero" in semantic_classes
                and (
                    facts["transparent_pixel_count"] == 0
                    or facts["hidden_rgb_nonzero_transparent_pixel_count"] == 0
                )
            ):
                raise FixtureV2Error(
                    f"{label} hidden-rgb-alpha-zero must exercise nonzero RGB "
                    "beneath transparent expected pixels"
                )
            receipt_id = common.identifier(
                expected["independent_decode_receipt_artifact_id"],
                f"{label}.expected.independent_decode_receipt_artifact_id",
            )
            if receipt_id not in artifacts or artifacts[receipt_id]["role"] != "independent-decode-receipt":
                raise FixtureV2Error(f"{label} independent-decode receipt artifact is invalid")
            receipt_artifact = artifacts[receipt_id]
            if receipt_artifact["generator_id"] != reference_id:
                raise FixtureV2Error(
                    f"{label} independent-decode receipt was not produced by its reference generator"
                )
            if receipt_artifact["license_id"] != reference_generator["license_id"]:
                raise FixtureV2Error(
                    f"{label} independent-decode receipt license differs from its reference generator"
                )
            receipt_data = artifact_paths[receipt_id].read_verified(
                f"{label} independent-decode receipt",
                maximum=common.MAX_JSON_BYTES,
                expected_size=receipt_artifact["size_bytes"],
                expected_sha256=receipt_artifact["sha256"],
            )
            receipt = receipt_validator.decode_receipt(receipt_data)
            reference_container = input_artifact
            reference_container_role = "input-container"
            if gate == "avif-encode":
                container_id = common.identifier(
                    expected["container_artifact_id"], f"{label}.expected.container_artifact_id"
                )
                if container_id not in artifacts or artifacts[container_id]["role"] != "expected-container":
                    raise FixtureV2Error(f"{label} expected encode container is invalid")
                reference_container = artifacts[container_id]
                container_generator = generators[reference_container["generator_id"]]
                if container_generator["role"] != "input-container-generator":
                    raise FixtureV2Error(
                        f"{label} expected encode container has the wrong generator role"
                    )
                _require_structurally_disjoint_generators(
                    independent_decoder=reference_generator,
                    container_generator=container_generator,
                    label=label,
                    counterpart="expected-container generator",
                )
                reference_container_role = "expected-container"
            _receipt_cross_binding(
                case_label=label,
                receipt=receipt,
                generator=reference_generator,
                container=reference_container,
                container_role=reference_container_role,
                rgba=rgba,
                alpha=alpha,
                pixel_facts=facts,
            )
            if gate == "avif-encode":
                if not _encode_request_supported(request):
                    raise FixtureV2Error(f"{label} accepted encode request violates the frozen candidate contract")
                input_facts = common.validate_pixel_facts(
                    case["input_pixel_facts"],
                    f"{label}.input_pixel_facts",
                    expected_contract="source-straight-rgba8-v1",
                )
                if request["encode"]["width"] != input_facts["width"] or request["encode"]["height"] != input_facts["height"]:
                    raise FixtureV2Error(f"{label} encode dimensions disagree with source pixel facts")
                common.verify_raw_pixel_facts(
                    artifact_paths[input_id],
                    None,
                    _binding_without_role(input_artifact),
                    None,
                    input_facts,
                    f"{label} source input",
                    maximum=common.MAX_FILE_BYTES,
                )
                observed_comparison = common.compare_rgba(
                    artifact_paths[rgba["artifact_id"]],
                    _binding_without_role(rgba),
                    facts,
                    artifact_paths[input_id],
                    _binding_without_role(input_artifact),
                    input_facts,
                    f"{label} fixture reference",
                )
                if not observed_comparison["dimensions_exact"] or not observed_comparison["alpha_exact"]:
                    raise FixtureV2Error(f"{label} fixture reference dimensions/alpha are not exact")
                if (
                    observed_comparison["max_rgb_channel_delta"] > comparison["max_rgb_channel_delta"]
                    or observed_comparison["rgb_absolute_error_sum"] > comparison["max_rgb_absolute_error_sum"]
                ):
                    raise FixtureV2Error(f"{label} fixture reference exceeds its RGB bounds")
                if (
                    "quality-100-lossy" in semantic_classes
                    and observed_comparison["rgb_absolute_error_sum"] == 0
                ):
                    raise FixtureV2Error(
                        f"{label} quality-100-lossy must observe nonzero RGB loss"
                    )
                if "hidden-rgb-alpha-zero" in semantic_classes:
                    if (
                        input_facts["transparent_pixel_count"] == 0
                        or input_facts[
                            "hidden_rgb_nonzero_transparent_pixel_count"
                        ]
                        == 0
                    ):
                        raise FixtureV2Error(
                            f"{label} hidden-rgb-alpha-zero must exercise nonzero RGB "
                            "beneath transparent source pixels"
                        )
                    if not observed_comparison["hidden_rgb_exact"]:
                        raise FixtureV2Error(
                            f"{label} hidden-rgb-alpha-zero must preserve exact hidden RGB"
                        )
                if (
                    "rgba8-soft-alpha-exact" in semantic_classes
                    and input_facts["partial_alpha_pixel_count"] == 0
                ):
                    raise FixtureV2Error(
                        f"{label} rgba8-soft-alpha-exact must exercise partial alpha"
                    )
            else:
                if case["input_pixel_facts"] is not None:
                    raise FixtureV2Error(f"{label}.input_pixel_facts is reserved for accepted encode")
                if expected["container_artifact_id"] is not None:
                    raise FixtureV2Error(f"{label} decode expectation must not name an output container")
        else:
            if case["input_pixel_facts"] is not None:
                raise FixtureV2Error(f"{label} rejected case must not declare accepted input pixel facts")
            if expected["outcome"] != "typed-rejection":
                raise FixtureV2Error(f"{label} rejected case must expect a typed rejection")
            for key in (
                "reference_generator_id",
                "container_artifact_id",
                "rgba_artifact_id",
                "alpha_artifact_id",
                "independent_decode_receipt_artifact_id",
                "pixel_facts",
                "comparison",
            ):
                if expected[key] is not None:
                    raise FixtureV2Error(f"{label} rejected case must set expected.{key} to null")
            rejection = _validate_rejection(
                expected["rejection"],
                f"{label}.expected.rejection",
                gate,
                semantic_classes,
            )
            if gate == "avif-encode" and rejection["stage"] == "encode-options" and _encode_request_supported(request):
                raise FixtureV2Error(f"{label} encode-options rejection uses a fully supported request")

        observed[gate]["case_ids"].append(case_id)
        observed[gate][disposition].update(semantic_classes)
        cases[case_id] = case
    if list(cases) != sorted(cases):
        raise FixtureV2Error("cases must be sorted by case_id")

    declared_coverage = common.exact_object(manifest["coverage"], set(GATES), "coverage")
    for gate in GATES:
        declared = common.exact_object(
            declared_coverage[gate], COVERAGE_OBSERVED_FIELDS, f"coverage.{gate}"
        )
        expected_case_ids = sorted(observed[gate]["case_ids"])
        expected_accepted = sorted(observed[gate]["accepted"])
        expected_rejected = sorted(observed[gate]["rejected"])
        if common.sorted_ids(declared["case_ids"], f"coverage.{gate}.case_ids") != expected_case_ids:
            raise FixtureV2Error(f"coverage.{gate}.case_ids does not match fixture cases")
        if common.sorted_ids(declared["accepted"], f"coverage.{gate}.accepted") != expected_accepted:
            raise FixtureV2Error(f"coverage.{gate}.accepted does not match fixture cases")
        if common.sorted_ids(declared["rejected"], f"coverage.{gate}.rejected") != expected_rejected:
            raise FixtureV2Error(f"coverage.{gate}.rejected does not match fixture cases")
        complete = status[GATE_TO_STATUS[gate]] == "definition-complete"
        if declared["complete"] is not complete:
            raise FixtureV2Error(f"coverage.{gate}.complete disagrees with fixture status")
        if complete and (
            expected_accepted != normalized_contract[gate]["accepted"]
            or expected_rejected != normalized_contract[gate]["rejected"]
        ):
            raise FixtureV2Error(f"coverage.{gate} is incomplete despite definition-complete status")

    return FixtureContext(
        manifest=manifest,
        artifact_root=root,
        artifacts=artifacts,
        artifact_paths=artifact_paths,
        generators=generators,
        cases=cases,
    )


def load_manifest(path: Path, *, artifact_root: Path) -> FixtureContext:
    manifest_root = common.AnchoredRoot(path.parent, "fixture manifest parent")
    data = manifest_root.file(path.name).read_verified(
        "fixture manifest v2", maximum=common.MAX_JSON_BYTES
    )
    return decode_manifest(data, artifact_root=artifact_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--artifact-root", required=True, type=Path)
    arguments = parser.parse_args(argv)
    try:
        context = load_manifest(arguments.manifest, artifact_root=arguments.artifact_root)
        complete = sum(
            value == "definition-complete"
            for value in context.manifest["fixture_status"].values()
        )
        print(
            f"valid {MANIFEST_ID}: cases={len(context.cases)}, "
            f"definition_complete_lanes={complete}, execution_observed=false, candidate_promoted=false"
        )
    except common.CodecV2Error as error:
        print(f"fixture manifest v2 validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
