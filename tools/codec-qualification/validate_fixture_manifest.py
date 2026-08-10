#!/usr/bin/env python3
"""Validate the external-media AVIF/HEIF qualification fixture manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.parse
from contextlib import ExitStack
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from verified_files import VerifiedFileError, open_verified_reader, read_verified_bytes


MANIFEST_ID = "bgd-codec-fixtures-v1"
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_EXTERNAL_FILE_BYTES = 1024 * 1024 * 1024
MAX_PIXELS = 150_000_000
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

GATE_KEYS = ("avif_decode", "avif_encode", "heif_decode")
FIXTURE_STATUSES = frozenset(
    {"incomplete", "definition-complete", "blocked-legal", "definition-rejected"}
)
REQUIRED_DESCRIPTOR_BINDINGS = (
    "candidate-contract-sha256",
    "candidate-record-sha256",
    "candidate-registry-sha256",
    "execution-options-sha256",
    "fixture-artifact-root-sha256",
    "fixture-manifest-sha256",
    "producer-revision",
    "producer-runner-sha256",
    "producer-runtime-sha256",
    "producer-target",
    "producer-toolchain-sha256",
)
REQUIRED_RESULT_BINDINGS = (
    "per-case-result-index-sha256",
    "resolved-run-identity",
    "result-artifacts-root-sha256",
    "result-attestation-self-sha256",
    "run-descriptor-sha256",
)
PENDING_PAYLOAD_BRIDGES = (
    "avif-encode-candidate-container-independent-decode-cross-binding",
)
CASE_TO_GATE = {
    "avif-decode": "avif_decode",
    "avif-encode": "avif_encode",
    "heif-decode": "heif_decode",
}
COVERAGE = {
    "avif_decode": {
        "accepted": (
            "clap-before-orientation",
            "hidden-rgb-alpha-zero",
            "icc-cicp-precedence",
            "irot-and-imir",
            "portrait-landscape-square",
            "still-rgb8",
            "still-rgba8-premultiplied",
            "still-rgba8-straight",
            "yuv-range-and-matrix",
        ),
        "rejected": (
            "declared-resource-limit",
            "gain-map",
            "grid-derived-image",
            "image-sequence",
            "invalid-extent-or-item-graph",
            "sample-transform",
            "truncated-or-malformed",
            "unsupported-bit-depth-or-hdr",
            "unsupported-brand-or-codec",
        ),
    },
    "avif_encode": {
        "accepted": (
            "deterministic-bounded-workers",
            "hidden-rgb-alpha-zero",
            "quality-100-lossy",
            "rgb8-quality-range",
            "rgba8-soft-alpha-exact",
            "yuv444-full-range",
        ),
        "rejected": (
            "alpha-quality-not-100",
            "dimension-pixel-allocation-limit",
            "quality-out-of-range",
            "unsupported-bit-depth-or-chroma",
            "worker-limit",
        ),
    },
    "heif_decode": {
        "accepted": (
            "hidden-rgb-alpha-zero",
            "icc-cicp-precedence",
            "irot-imir-clap",
            "portrait-landscape-square",
            "still-hevc-rgb8",
            "still-hevc-rgba8-premultiplied",
            "still-hevc-rgba8-straight",
            "yuv-range-and-matrix",
        ),
        "rejected": (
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
        ),
    },
}

_ID = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REVISION = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SEMVER = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+"
    r"(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?"
    r"(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$"
)
_PLACEHOLDER = re.compile(r"\b(?:example|placeholder|tbd|todo|unknown)\b", re.I)

_MANIFEST_FIELDS = frozenset(
    {
        "schema_version",
        "manifest_id",
        "qualification_only",
        "media_storage",
        "fixture_status",
        "candidate_execution_contract",
        "coverage_contract",
        "generators",
        "licenses",
        "artifacts",
        "cases",
    }
)
_EXECUTION_CONTRACT_FIELDS = frozenset(
    {
        "implementation_status",
        "fixture_manifest_is_execution_evidence",
        "fixture_definition_can_promote",
        "pending_payload_bridges",
        "required_descriptor_bindings",
        "required_result_bindings",
    }
)
_BINDING_FIELDS = frozenset({"path", "sha256", "size_bytes"})
_ARCHIVE_FIELDS = frozenset({"url", "sha256", "size_bytes"})
_GENERATOR_FIELDS = frozenset(
    {
        "generator_id",
        "role",
        "name",
        "version",
        "implementation_family",
        "independent_of_candidate",
        "source_url",
        "immutable_revision",
        "source_archive",
        "executable",
        "recipe",
        "license_id",
    }
)
_LICENSE_FIELDS = frozenset(
    {
        "license_id",
        "spdx",
        "license_url",
        "source_page",
        "evidence",
        "distribution",
        "review_status",
        "reviewer_name",
        "review_date",
    }
)
_ARTIFACT_FIELDS = frozenset(
    {
        "artifact_id",
        "role",
        "path",
        "sha256",
        "size_bytes",
        "media_type",
        "generator_id",
        "license_id",
    }
)
_CASE_FIELDS = frozenset(
    {
        "case_id",
        "gate",
        "disposition",
        "semantic_classes",
        "input_artifact_id",
        "input_pixel_facts",
        "expected",
    }
)
_EXPECTED_FIELDS = frozenset(
    {
        "outcome",
        "reference_generator_id",
        "container_artifact_id",
        "rgba_artifact_id",
        "alpha_artifact_id",
        "pixel_facts",
        "comparison",
        "rejection",
    }
)
_PIXEL_FIELDS = frozenset(
    {
        "pixel_contract",
        "width",
        "height",
        "rgba_sha256",
        "alpha_sha256",
        "alpha_min",
        "alpha_max",
        "alpha_level_count",
        "transparent_pixel_count",
        "partial_alpha_pixel_count",
        "opaque_pixel_count",
        "hidden_rgb_nonzero_transparent_pixel_count",
        "hidden_rgb_sha256",
        "orientation_contract",
        "color_contract",
        "alpha_contract",
    }
)
_COMPARISON_FIELDS = frozenset(
    {"mode", "dimensions", "alpha", "max_rgb_channel_delta", "max_rgb_absolute_error_sum"}
)
_REJECTION_FIELDS = frozenset(
    {"error_code", "stage", "full_decode_started", "partial_output_created"}
)
_FORBIDDEN_REFERENCE_FAMILIES = frozenset(
    {"dav1d", "image-rs", "libaom", "libavif", "libde265", "libheif", "ravif"}
)


class FixtureManifestError(RuntimeError):
    """Raised when fixture metadata or external bytes fail closed."""


def _reject_constant(value: str) -> None:
    raise FixtureManifestError(f"manifest contains invalid JSON number {value}")


def _reject_float(value: str) -> None:
    raise FixtureManifestError(f"manifest must not contain floating-point number {value}")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise FixtureManifestError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _object(value: Any, fields: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FixtureManifestError(f"{label} must be an object")
    missing = sorted(fields.difference(value))
    extra = sorted(set(value).difference(fields))
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {missing}")
        if extra:
            details.append(f"unexpected {extra}")
        raise FixtureManifestError(f"{label} has invalid fields: {', '.join(details)}")
    return value


def _text(value: Any, label: str, minimum: int = 1) -> str:
    if not isinstance(value, str) or len(value.strip()) < minimum:
        raise FixtureManifestError(f"{label} must contain at least {minimum} characters")
    if any(ord(character) < 32 for character in value):
        raise FixtureManifestError(f"{label} contains a control character")
    return value.strip()


def _identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise FixtureManifestError(f"{label} must be a lowercase ASCII identifier")
    return value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise FixtureManifestError(f"{label} must be a lowercase SHA-256")
    return value


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or not minimum <= value <= maximum
    ):
        raise FixtureManifestError(f"{label} must be an integer in {minimum}..={maximum}")
    return value


def _url(value: Any, label: str) -> str:
    url = _text(value, label)
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise FixtureManifestError(
            f"{label} must be a credential-free HTTPS URL without a fragment"
        )
    return url


def _path(value: Any, label: str) -> str:
    path = _text(value, label)
    if "\\" in path or "\x00" in path or ":" in path:
        raise FixtureManifestError(f"{label} contains an unsafe path character")
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise FixtureManifestError(f"{label} contains an unsafe path component")
    if PurePosixPath(path).is_absolute():
        raise FixtureManifestError(f"{label} must be relative")
    return path


def _date(value: Any, label: str) -> str:
    text = _text(value, label)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as error:
        raise FixtureManifestError(f"{label} must be a real YYYY-MM-DD date") from error
    if parsed.isoformat() != text or parsed > date.today():
        raise FixtureManifestError(f"{label} must be a real nonfuture YYYY-MM-DD date")
    return text


def _sorted_ids(value: Any, label: str, maximum: int = 128) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        raise FixtureManifestError(f"{label} must be a bounded nonempty array")
    result = [_identifier(item, f"{label}[{index}]") for index, item in enumerate(value)]
    if result != sorted(set(result)):
        raise FixtureManifestError(f"{label} must be sorted and unique")
    return result


def _array(value: Any, label: str, maximum: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > maximum:
        raise FixtureManifestError(f"{label} must be a bounded array")
    return value


def _register_binding(
    value: Any,
    label: str,
    bindings: dict[str, tuple[str, int]],
    maximum: int = MAX_EXTERNAL_FILE_BYTES,
) -> tuple[str, str, int]:
    binding = _object(value, _BINDING_FIELDS, label)
    path = _path(binding["path"], f"{label}.path")
    digest = _digest(binding["sha256"], f"{label}.sha256")
    size = _integer(binding["size_bytes"], f"{label}.size_bytes", 1, maximum)
    identity = (digest, size)
    previous = bindings.setdefault(path, identity)
    if previous != identity:
        raise FixtureManifestError(f"external path {path!r} has conflicting identities")
    return path, digest, size


def _source_archive(value: Any, label: str) -> None:
    archive = _object(value, _ARCHIVE_FIELDS, label)
    _url(archive["url"], f"{label}.url")
    _digest(archive["sha256"], f"{label}.sha256")
    _integer(archive["size_bytes"], f"{label}.size_bytes", 1, 2_147_483_648)


def _validate_coverage(value: Any) -> None:
    coverage = _object(value, frozenset(GATE_KEYS), "coverage_contract")
    for gate in GATE_KEYS:
        group = _object(
            coverage[gate], frozenset({"accepted", "rejected"}), f"coverage_contract.{gate}"
        )
        for disposition in ("accepted", "rejected"):
            observed = tuple(_sorted_ids(group[disposition], f"coverage_contract.{gate}.{disposition}"))
            if observed != COVERAGE[gate][disposition]:
                raise FixtureManifestError(
                    f"coverage_contract.{gate}.{disposition} must match the immutable v1 contract"
                )


def _validate_execution_contract(value: Any) -> None:
    label = "candidate_execution_contract"
    contract = _object(value, _EXECUTION_CONTRACT_FIELDS, label)
    if contract["implementation_status"] != "contracts-implemented-runner-pending":
        raise FixtureManifestError(
            f"{label}.implementation_status must remain contracts-implemented-runner-pending "
            "until a separate execution runner lands"
        )
    if contract["fixture_manifest_is_execution_evidence"] is not False:
        raise FixtureManifestError(f"{label} cannot treat fixture definitions as execution evidence")
    if contract["fixture_definition_can_promote"] is not False:
        raise FixtureManifestError(f"{label} cannot make a fixture definition promotion-eligible")
    pending_bridges = contract["pending_payload_bridges"]
    if not isinstance(pending_bridges, list) or tuple(pending_bridges) != PENDING_PAYLOAD_BRIDGES:
        raise FixtureManifestError(
            f"{label}.pending_payload_bridges must retain the exact v1 blocker set"
        )
    descriptor_bindings = contract["required_descriptor_bindings"]
    result_bindings = contract["required_result_bindings"]
    if not isinstance(descriptor_bindings, list) or tuple(descriptor_bindings) != REQUIRED_DESCRIPTOR_BINDINGS:
        raise FixtureManifestError(
            f"{label}.required_descriptor_bindings must match the immutable v1 contract"
        )
    if not isinstance(result_bindings, list) or tuple(result_bindings) != REQUIRED_RESULT_BINDINGS:
        raise FixtureManifestError(
            f"{label}.required_result_bindings must match the immutable v1 contract"
        )


def _validate_license(
    value: Any,
    index: int,
    bindings: dict[str, tuple[str, int]],
) -> tuple[str, bool]:
    label = f"licenses[{index}]"
    license_record = _object(value, _LICENSE_FIELDS, label)
    license_id = _identifier(license_record["license_id"], f"{label}.license_id")
    _text(license_record["spdx"], f"{label}.spdx", 3)
    _url(license_record["license_url"], f"{label}.license_url")
    _url(license_record["source_page"], f"{label}.source_page")
    _register_binding(license_record["evidence"], f"{label}.evidence", bindings, 64 * 1024 * 1024)
    distribution = license_record["distribution"]
    review = license_record["review_status"]
    if distribution not in {"redistributable", "restricted", "pending"}:
        raise FixtureManifestError(f"{label}.distribution is unsupported")
    if review not in {"approved", "rejected", "pending"}:
        raise FixtureManifestError(f"{label}.review_status is unsupported")
    reviewer = license_record["reviewer_name"]
    review_date = license_record["review_date"]
    if review in {"approved", "rejected"}:
        name = _text(reviewer, f"{label}.reviewer_name", 5)
        if len(name.split()) < 2 or _PLACEHOLDER.search(name):
            raise FixtureManifestError(f"{label}.reviewer_name must name an individual")
        _date(review_date, f"{label}.review_date")
    elif reviewer is not None or review_date is not None:
        raise FixtureManifestError(f"{label} pending review must not claim a reviewer or date")
    approved = review == "approved" and distribution == "redistributable"
    if review == "approved" and not approved:
        raise FixtureManifestError(f"{label} cannot approve non-redistributable media")
    return license_id, approved


def _validate_generator(
    value: Any,
    index: int,
    bindings: dict[str, tuple[str, int]],
) -> tuple[str, dict[str, Any]]:
    label = f"generators[{index}]"
    generator = _object(value, _GENERATOR_FIELDS, label)
    generator_id = _identifier(generator["generator_id"], f"{label}.generator_id")
    if generator["role"] not in {
        "input-container-generator",
        "input-raster-generator",
        "independent-reference",
        "malformed-mutator",
    }:
        raise FixtureManifestError(f"{label}.role is unsupported")
    name = _text(generator["name"], f"{label}.name", 3)
    if _PLACEHOLDER.search(name):
        raise FixtureManifestError(f"{label}.name must not be placeholder text")
    if not isinstance(generator["version"], str) or not _SEMVER.fullmatch(generator["version"]):
        raise FixtureManifestError(f"{label}.version must be SemVer")
    family = _identifier(generator["implementation_family"], f"{label}.implementation_family")
    if not isinstance(generator["independent_of_candidate"], bool):
        raise FixtureManifestError(f"{label}.independent_of_candidate must be boolean")
    if generator["role"] == "independent-reference":
        if generator["independent_of_candidate"] is not True:
            raise FixtureManifestError(f"{label} reference generator must be independent")
        if family in _FORBIDDEN_REFERENCE_FAMILIES:
            raise FixtureManifestError(f"{label} uses the candidate codec family {family!r}")
    _url(generator["source_url"], f"{label}.source_url")
    if not isinstance(generator["immutable_revision"], str) or not _REVISION.fullmatch(
        generator["immutable_revision"]
    ):
        raise FixtureManifestError(f"{label}.immutable_revision must be 40 or 64 hex")
    _source_archive(generator["source_archive"], f"{label}.source_archive")
    _register_binding(generator["executable"], f"{label}.executable", bindings)
    _register_binding(generator["recipe"], f"{label}.recipe", bindings, 64 * 1024 * 1024)
    _identifier(generator["license_id"], f"{label}.license_id")
    return generator_id, generator


def _validate_artifact(
    value: Any,
    index: int,
    bindings: dict[str, tuple[str, int]],
) -> tuple[str, dict[str, Any]]:
    label = f"artifacts[{index}]"
    artifact = _object(value, _ARTIFACT_FIELDS, label)
    artifact_id = _identifier(artifact["artifact_id"], f"{label}.artifact_id")
    roles = {
        "input-container",
        "input-rgba",
        "expected-container",
        "expected-rgba",
        "expected-alpha",
    }
    if artifact["role"] not in roles:
        raise FixtureManifestError(f"{label}.role is unsupported")
    path, digest, size = _register_binding(
        {key: artifact[key] for key in _BINDING_FIELDS}, label, bindings
    )
    artifact["path"], artifact["sha256"], artifact["size_bytes"] = path, digest, size
    media_type = artifact["media_type"]
    container_types = {"image/avif", "image/heic", "image/heif"}
    if artifact["role"] in {"input-container", "expected-container"}:
        if media_type not in container_types:
            raise FixtureManifestError(f"{label} container role has a non-container media type")
    elif artifact["role"] in {"input-rgba", "expected-rgba"}:
        if media_type != "application/x-bgd-rgba8":
            raise FixtureManifestError(f"{label} RGBA role must use raw RGBA8 media")
    elif media_type != "application/x-bgd-alpha8":
        raise FixtureManifestError(f"{label} alpha role must use raw alpha8 media")
    _identifier(artifact["generator_id"], f"{label}.generator_id")
    _identifier(artifact["license_id"], f"{label}.license_id")
    return artifact_id, artifact


def _validate_pixel_facts(
    value: Any,
    label: str,
    *,
    expected_contract: str,
) -> dict[str, Any]:
    facts = _object(value, _PIXEL_FIELDS, label)
    if facts["pixel_contract"] != expected_contract:
        raise FixtureManifestError(
            f"{label}.pixel_contract must be {expected_contract!r}"
        )
    width = _integer(facts["width"], f"{label}.width", 1, 65535)
    height = _integer(facts["height"], f"{label}.height", 1, 65535)
    pixels = width * height
    if pixels > MAX_PIXELS:
        raise FixtureManifestError(f"{label} exceeds the pixel limit")
    _digest(facts["rgba_sha256"], f"{label}.rgba_sha256")
    _digest(facts["alpha_sha256"], f"{label}.alpha_sha256")
    alpha_min = _integer(facts["alpha_min"], f"{label}.alpha_min", 0, 255)
    alpha_max = _integer(facts["alpha_max"], f"{label}.alpha_max", 0, 255)
    if alpha_min > alpha_max:
        raise FixtureManifestError(f"{label}.alpha_min exceeds alpha_max")
    _integer(facts["alpha_level_count"], f"{label}.alpha_level_count", 1, 256)
    counts = []
    for key in ("transparent_pixel_count", "partial_alpha_pixel_count", "opaque_pixel_count"):
        counts.append(_integer(facts[key], f"{label}.{key}", 0, pixels))
    if sum(counts) != pixels:
        raise FixtureManifestError(f"{label} alpha population counts do not sum to dimensions")
    hidden_count = _integer(
        facts["hidden_rgb_nonzero_transparent_pixel_count"],
        f"{label}.hidden_rgb_nonzero_transparent_pixel_count",
        0,
        counts[0],
    )
    hidden_hash = facts["hidden_rgb_sha256"]
    if counts[0] == 0:
        if hidden_hash is not None or hidden_count != 0:
            raise FixtureManifestError(f"{label} has hidden-RGB facts without transparent pixels")
    else:
        _digest(hidden_hash, f"{label}.hidden_rgb_sha256")
    if facts["color_contract"] != "srgb8-v1":
        raise FixtureManifestError(f"{label}.color_contract is unsupported")
    if facts["alpha_contract"] != "straight-unassociated-dirty-v1":
        raise FixtureManifestError(f"{label}.alpha_contract is unsupported")
    orientation_contract = _identifier(
        facts["orientation_contract"], f"{label}.orientation_contract"
    )
    if expected_contract == "source-straight-rgba8-v1" and orientation_contract != "identity":
        raise FixtureManifestError(f"{label} source pixels must use identity orientation")
    return facts


def _validate_comparison(value: Any, label: str, pixels: int) -> dict[str, Any]:
    comparison = _object(value, _COMPARISON_FIELDS, label)
    mode = comparison["mode"]
    if mode not in {"exact-rgba8", "bounded-rgb8-exact-alpha"}:
        raise FixtureManifestError(f"{label}.mode is unsupported")
    if comparison["dimensions"] != "exact" or comparison["alpha"] != "exact":
        raise FixtureManifestError(f"{label} must require exact dimensions and alpha")
    maximum_delta = _integer(
        comparison["max_rgb_channel_delta"], f"{label}.max_rgb_channel_delta", 0, 255
    )
    maximum_sum = _integer(
        comparison["max_rgb_absolute_error_sum"],
        f"{label}.max_rgb_absolute_error_sum",
        0,
        pixels * 3 * 255,
    )
    if mode == "exact-rgba8" and (maximum_delta != 0 or maximum_sum != 0):
        raise FixtureManifestError(f"{label} exact mode must use zero RGB tolerances")
    if mode == "bounded-rgb8-exact-alpha" and (maximum_delta == 0 or maximum_sum == 0):
        raise FixtureManifestError(f"{label} bounded mode requires positive integer tolerances")
    if maximum_sum > pixels * 3 * maximum_delta:
        raise FixtureManifestError(f"{label} aggregate tolerance exceeds its channel bound")
    return comparison


def _approved_artifact(
    artifact_id: Any,
    expected_role: str,
    label: str,
    artifacts: dict[str, dict[str, Any]],
    generators: dict[str, dict[str, Any]],
    approved_licenses: set[str],
) -> dict[str, Any]:
    identifier = _identifier(artifact_id, label)
    if identifier not in artifacts:
        raise FixtureManifestError(f"{label} references unknown artifact {identifier!r}")
    artifact = artifacts[identifier]
    if artifact["role"] != expected_role:
        raise FixtureManifestError(f"{label} must reference role {expected_role!r}")
    if artifact["generator_id"] not in generators:
        raise FixtureManifestError(f"{label} artifact references an unknown generator")
    if artifact["license_id"] not in approved_licenses:
        raise FixtureManifestError(f"{label} artifact lacks an approved named-human license record")
    generator = generators[artifact["generator_id"]]
    if generator["license_id"] not in approved_licenses:
        raise FixtureManifestError(f"{label} generator lacks an approved named-human license record")
    return artifact


def _validate_case(
    value: Any,
    index: int,
    artifacts: dict[str, dict[str, Any]],
    generators: dict[str, dict[str, Any]],
    approved_licenses: set[str],
) -> tuple[
    str,
    str,
    str,
    set[str],
    dict[str, Any] | None,
    dict[str, Any] | None,
]:
    label = f"cases[{index}]"
    case = _object(value, _CASE_FIELDS, label)
    case_id = _identifier(case["case_id"], f"{label}.case_id")
    if case["gate"] not in CASE_TO_GATE:
        raise FixtureManifestError(f"{label}.gate is unsupported")
    gate = CASE_TO_GATE[case["gate"]]
    disposition = case["disposition"]
    if disposition not in {"accepted", "rejected"}:
        raise FixtureManifestError(f"{label}.disposition is unsupported")
    semantic_classes = set(_sorted_ids(case["semantic_classes"], f"{label}.semantic_classes", 4))
    allowed = set(COVERAGE[gate][disposition])
    if not semantic_classes.issubset(allowed):
        raise FixtureManifestError(f"{label} contains a semantic class outside its gate/disposition")

    input_role = "input-rgba" if gate == "avif_encode" else "input-container"
    input_artifact = _approved_artifact(
        case["input_artifact_id"], input_role, f"{label}.input_artifact_id", artifacts, generators, approved_licenses
    )
    input_generator_role = generators[input_artifact["generator_id"]]["role"]
    allowed_input_roles = (
        {"input-raster-generator"}
        if gate == "avif_encode"
        else {"input-container-generator", "malformed-mutator"}
    )
    if input_generator_role not in allowed_input_roles:
        raise FixtureManifestError(f"{label} input artifact has the wrong generator role")
    if gate == "avif_decode" and input_artifact["media_type"] != "image/avif":
        raise FixtureManifestError(f"{label} AVIF decode input must be image/avif")
    if gate == "heif_decode" and input_artifact["media_type"] not in {"image/heic", "image/heif"}:
        raise FixtureManifestError(f"{label} HEIF decode input has the wrong media type")

    input_pixel_facts = None
    if gate == "avif_encode" and disposition == "accepted":
        input_pixel_facts = _validate_pixel_facts(
            case["input_pixel_facts"],
            f"{label}.input_pixel_facts",
            expected_contract="source-straight-rgba8-v1",
        )
        input_pixels = input_pixel_facts["width"] * input_pixel_facts["height"]
        if input_artifact["size_bytes"] != input_pixels * 4:
            raise FixtureManifestError(
                f"{label} raw input RGBA size disagrees with input pixel facts"
            )
        if input_artifact["sha256"] != input_pixel_facts["rgba_sha256"]:
            raise FixtureManifestError(
                f"{label} input RGBA hash disagrees with input pixel facts"
            )
    elif case["input_pixel_facts"] is not None:
        raise FixtureManifestError(
            f"{label}.input_pixel_facts is permitted only for accepted AVIF encode cases"
        )

    expected = _object(case["expected"], _EXPECTED_FIELDS, f"{label}.expected")
    pixel_facts = None
    if disposition == "accepted":
        outcome = expected["outcome"]
        required_outcome = (
            "encoded-container-and-independent-rgba8"
            if gate == "avif_encode"
            else "decoded-rgba8"
        )
        if outcome != required_outcome or expected["rejection"] is not None:
            raise FixtureManifestError(f"{label} accepted outcome disagrees with its gate")
        reference_id = _identifier(
            expected["reference_generator_id"], f"{label}.expected.reference_generator_id"
        )
        if reference_id not in generators:
            raise FixtureManifestError(f"{label} references an unknown reference generator")
        reference = generators[reference_id]
        if reference["role"] != "independent-reference" or not reference["independent_of_candidate"]:
            raise FixtureManifestError(f"{label} accepted facts require an independent reference")
        if reference["implementation_family"] == generators[input_artifact["generator_id"]]["implementation_family"]:
            raise FixtureManifestError(
                f"{label} reference and input generators must use different implementation families"
            )
        if reference["license_id"] not in approved_licenses:
            raise FixtureManifestError(f"{label} reference generator license is not approved")
        rgba = _approved_artifact(
            expected["rgba_artifact_id"], "expected-rgba", f"{label}.expected.rgba_artifact_id",
            artifacts, generators, approved_licenses
        )
        alpha = _approved_artifact(
            expected["alpha_artifact_id"], "expected-alpha", f"{label}.expected.alpha_artifact_id",
            artifacts, generators, approved_licenses
        )
        if rgba["generator_id"] != reference_id or alpha["generator_id"] != reference_id:
            raise FixtureManifestError(f"{label} expected planes were not produced by the reference generator")
        pixel_facts = _validate_pixel_facts(
            expected["pixel_facts"],
            f"{label}.expected.pixel_facts",
            expected_contract="oriented-straight-rgba8-v1",
        )
        pixels = pixel_facts["width"] * pixel_facts["height"]
        if rgba["size_bytes"] != pixels * 4 or alpha["size_bytes"] != pixels:
            raise FixtureManifestError(f"{label} raw expected plane sizes disagree with dimensions")
        if rgba["sha256"] != pixel_facts["rgba_sha256"] or alpha["sha256"] != pixel_facts["alpha_sha256"]:
            raise FixtureManifestError(f"{label} pixel fact hashes disagree with expected artifacts")
        comparison = _validate_comparison(
            expected["comparison"], f"{label}.expected.comparison", pixels
        )
        if "quality-100-lossy" in semantic_classes and comparison["mode"] != "bounded-rgb8-exact-alpha":
            raise FixtureManifestError(f"{label} quality 100 must retain an explicit lossy RGB tolerance")
        if gate == "avif_encode":
            if (
                pixel_facts["width"] != input_pixel_facts["width"]
                or pixel_facts["height"] != input_pixel_facts["height"]
            ):
                raise FixtureManifestError(
                    f"{label} encode source and independent reference dimensions differ"
                )
            container = _approved_artifact(
                expected["container_artifact_id"], "expected-container",
                f"{label}.expected.container_artifact_id", artifacts, generators, approved_licenses
            )
            if container["media_type"] != "image/avif":
                raise FixtureManifestError(f"{label} encoded output reference must be image/avif")
            if generators[container["generator_id"]]["role"] != "input-container-generator":
                raise FixtureManifestError(f"{label} expected container has the wrong generator role")
        elif expected["container_artifact_id"] is not None:
            raise FixtureManifestError(f"{label} decode expectation must not name an output container")
    else:
        if expected["outcome"] != "typed-rejection":
            raise FixtureManifestError(f"{label} rejected case must expect a typed rejection")
        for key in (
            "reference_generator_id",
            "container_artifact_id",
            "rgba_artifact_id",
            "alpha_artifact_id",
            "pixel_facts",
            "comparison",
        ):
            if expected[key] is not None:
                raise FixtureManifestError(f"{label} rejected case must set expected.{key} to null")
        rejection = _object(expected["rejection"], _REJECTION_FIELDS, f"{label}.expected.rejection")
        _identifier(rejection["error_code"], f"{label}.expected.rejection.error_code")
        if rejection["stage"] not in {"container-probe", "decode", "encode-options", "encode"}:
            raise FixtureManifestError(f"{label}.expected.rejection.stage is unsupported")
        if not isinstance(rejection["full_decode_started"], bool):
            raise FixtureManifestError(f"{label}.expected.rejection.full_decode_started must be boolean")
        if rejection["partial_output_created"] is not False:
            raise FixtureManifestError(f"{label} rejection must not create a partial output")
        if gate == "avif_encode" and rejection["full_decode_started"]:
            raise FixtureManifestError(f"{label} encoder option rejection cannot claim a full decode")
        if "truncated-or-malformed" not in semantic_classes and rejection["full_decode_started"]:
            raise FixtureManifestError(f"{label} unsupported/resource case must reject before full decode")
    return case_id, gate, disposition, semantic_classes, pixel_facts, input_pixel_facts


def _is_contained(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _verify_external_root(root: Path, bindings: dict[str, tuple[str, int]]) -> Path:
    if root.is_symlink():
        raise FixtureManifestError("external artifact root must not be a symlink")
    try:
        resolved = root.resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError) as error:
        raise FixtureManifestError(f"cannot resolve external artifact root: {error}") from error
    if not resolved.is_dir():
        raise FixtureManifestError("external artifact root must be a directory")
    repository = REPOSITORY_ROOT.resolve(strict=True)
    if _is_contained(resolved, repository) or _is_contained(repository, resolved):
        raise FixtureManifestError("codec media root must be disjoint from the repository")
    for relative, (expected_hash, expected_size) in sorted(bindings.items()):
        candidate = resolved.joinpath(*PurePosixPath(relative).parts)
        current = resolved
        for part in PurePosixPath(relative).parts:
            current /= part
            if current.is_symlink():
                raise FixtureManifestError(f"external artifact path must not use symlinks: {relative}")
        try:
            final = candidate.resolve(strict=True)
            final.relative_to(resolved)
        except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
            raise FixtureManifestError(f"cannot resolve external artifact {relative!r}: {error}") from error
        try:
            with open_verified_reader(
                candidate,
                f"external artifact {relative!r}",
                maximum=MAX_EXTERNAL_FILE_BYTES,
                minimum=1,
                expected_size=expected_size,
                expected_sha256=expected_hash,
            ):
                pass
        except VerifiedFileError as error:
            raise FixtureManifestError(str(error)) from error
    return resolved


def _external_artifact_path(root: Path, artifact: dict[str, Any]) -> Path:
    return root.joinpath(*PurePosixPath(artifact["path"]).parts)


def _verify_one_rgba_fact_set(
    root: Path,
    *,
    case_id: str,
    fact_label: str,
    facts: dict[str, Any],
    rgba_artifact: dict[str, Any],
    alpha_artifact: dict[str, Any] | None,
) -> None:
    rgba_path = _external_artifact_path(root, rgba_artifact)
    alpha_path = (
        _external_artifact_path(root, alpha_artifact)
        if alpha_artifact is not None
        else None
    )
    transparent = partial = opaque = hidden_nonzero = pixel_count = 0
    levels: set[int] = set()
    alpha_hasher = hashlib.sha256()
    hidden_hasher = hashlib.sha256()
    try:
        with ExitStack() as stack:
            rgba_file = stack.enter_context(
                open_verified_reader(
                    rgba_path,
                    f"case {case_id!r} {fact_label} RGBA artifact",
                    maximum=MAX_EXTERNAL_FILE_BYTES,
                    minimum=1,
                    expected_size=rgba_artifact["size_bytes"],
                    expected_sha256=rgba_artifact["sha256"],
                )
            )
            alpha_file = (
                stack.enter_context(
                    open_verified_reader(
                        alpha_path,
                        f"case {case_id!r} {fact_label} alpha artifact",
                        maximum=MAX_EXTERNAL_FILE_BYTES,
                        minimum=1,
                        expected_size=alpha_artifact["size_bytes"],
                        expected_sha256=alpha_artifact["sha256"],
                    )
                )
                if alpha_path is not None and alpha_artifact is not None
                else None
            )
            while rgba_chunk := rgba_file.read(1024 * 1024):
                if len(rgba_chunk) % 4 != 0:
                    raise FixtureManifestError(
                        f"case {case_id!r} has a truncated {fact_label} RGBA plane"
                    )
                alpha_chunk = rgba_chunk[3::4]
                pixel_count += len(alpha_chunk)
                alpha_hasher.update(alpha_chunk)
                if alpha_file is not None:
                    recorded_alpha = alpha_file.read(len(alpha_chunk))
                    if recorded_alpha != alpha_chunk:
                        raise FixtureManifestError(
                            f"case {case_id!r} {fact_label} RGBA and alpha planes disagree"
                        )
                for index, alpha_value in enumerate(alpha_chunk):
                    levels.add(alpha_value)
                    if alpha_value == 0:
                        transparent += 1
                        rgb = rgba_chunk[index * 4 : index * 4 + 3]
                        hidden_hasher.update(rgb)
                        if any(rgb):
                            hidden_nonzero += 1
                    elif alpha_value == 255:
                        opaque += 1
                    else:
                        partial += 1
            if alpha_file is not None and alpha_file.read(1):
                raise FixtureManifestError(
                    f"case {case_id!r} has trailing {fact_label} alpha bytes"
                )
    except VerifiedFileError as error:
        raise FixtureManifestError(str(error)) from error
    declared_pixels = facts["width"] * facts["height"]
    if pixel_count != declared_pixels:
        raise FixtureManifestError(
            f"case {case_id!r} {fact_label} RGBA length does not match dimensions"
        )
    if alpha_hasher.hexdigest() != facts["alpha_sha256"]:
        raise FixtureManifestError(
            f"case {case_id!r} {fact_label} alpha hash does not match raw RGBA"
        )
    observed = {
        "alpha_min": min(levels),
        "alpha_max": max(levels),
        "alpha_level_count": len(levels),
        "transparent_pixel_count": transparent,
        "partial_alpha_pixel_count": partial,
        "opaque_pixel_count": opaque,
        "hidden_rgb_nonzero_transparent_pixel_count": hidden_nonzero,
    }
    for key, observed_value in observed.items():
        if facts[key] != observed_value:
            raise FixtureManifestError(
                f"case {case_id!r} declared {fact_label} {key} does not match raw facts"
            )
    expected_hidden = hidden_hasher.hexdigest() if transparent else None
    if facts["hidden_rgb_sha256"] != expected_hidden:
        raise FixtureManifestError(
            f"case {case_id!r} {fact_label} hidden RGB hash does not match raw facts"
        )


def _verify_encode_reference_comparison(
    root: Path,
    *,
    case: dict[str, Any],
    artifacts: dict[str, dict[str, Any]],
) -> None:
    expected = case["expected"]
    input_path = _external_artifact_path(root, artifacts[case["input_artifact_id"]])
    reference_path = _external_artifact_path(
        root, artifacts[expected["rgba_artifact_id"]]
    )
    maximum_delta = 0
    absolute_error_sum = 0
    input_artifact = artifacts[case["input_artifact_id"]]
    reference_artifact = artifacts[expected["rgba_artifact_id"]]
    try:
        with open_verified_reader(
            input_path,
            f"case {case['case_id']!r} encode source RGBA artifact",
            maximum=MAX_EXTERNAL_FILE_BYTES,
            minimum=1,
            expected_size=input_artifact["size_bytes"],
            expected_sha256=input_artifact["sha256"],
        ) as input_file, open_verified_reader(
            reference_path,
            f"case {case['case_id']!r} encode reference RGBA artifact",
            maximum=MAX_EXTERNAL_FILE_BYTES,
            minimum=1,
            expected_size=reference_artifact["size_bytes"],
            expected_sha256=reference_artifact["sha256"],
        ) as reference_file:
            while input_chunk := input_file.read(1024 * 1024):
                reference_chunk = reference_file.read(len(input_chunk))
                if len(reference_chunk) != len(input_chunk):
                    raise FixtureManifestError(
                        f"case {case['case_id']!r} encode source/reference lengths differ"
                    )
                for index in range(0, len(input_chunk), 4):
                    if input_chunk[index + 3] != reference_chunk[index + 3]:
                        raise FixtureManifestError(
                            f"case {case['case_id']!r} encode reference alpha is not exact"
                        )
                    for channel in range(3):
                        delta = abs(
                            input_chunk[index + channel]
                            - reference_chunk[index + channel]
                        )
                        maximum_delta = max(maximum_delta, delta)
                        absolute_error_sum += delta
            if reference_file.read(1):
                raise FixtureManifestError(
                    f"case {case['case_id']!r} encode source/reference lengths differ"
                )
    except VerifiedFileError as error:
        raise FixtureManifestError(str(error)) from error
    comparison = expected["comparison"]
    if (
        maximum_delta > comparison["max_rgb_channel_delta"]
        or absolute_error_sum > comparison["max_rgb_absolute_error_sum"]
    ):
        raise FixtureManifestError(
            f"case {case['case_id']!r} encode reference exceeds its declared RGB bounds"
        )


def _verify_raw_facts(
    root: Path,
    cases: list[dict[str, Any]],
    artifacts: dict[str, dict[str, Any]],
) -> None:
    for case in cases:
        if case["disposition"] != "accepted":
            continue
        expected = case["expected"]
        _verify_one_rgba_fact_set(
            root,
            case_id=case["case_id"],
            fact_label="independent-reference",
            facts=expected["pixel_facts"],
            rgba_artifact=artifacts[expected["rgba_artifact_id"]],
            alpha_artifact=artifacts[expected["alpha_artifact_id"]],
        )
        if case["gate"] == "avif-encode":
            _verify_one_rgba_fact_set(
                root,
                case_id=case["case_id"],
                fact_label="source-input",
                facts=case["input_pixel_facts"],
                rgba_artifact=artifacts[case["input_artifact_id"]],
                alpha_artifact=None,
            )
            _verify_encode_reference_comparison(
                root,
                case=case,
                artifacts=artifacts,
            )


def decode_manifest(data: bytes, *, artifact_root: Path | None = None) -> dict[str, Any]:
    if len(data) > MAX_MANIFEST_BYTES:
        raise FixtureManifestError("fixture manifest exceeds its byte limit")
    try:
        manifest = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
            parse_float=_reject_float,
        )
    except UnicodeDecodeError as error:
        raise FixtureManifestError(f"fixture manifest is not UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise FixtureManifestError(f"cannot parse fixture manifest: {error}") from error
    manifest = _object(manifest, _MANIFEST_FIELDS, "manifest")
    if manifest["schema_version"] != 1 or manifest["manifest_id"] != MANIFEST_ID:
        raise FixtureManifestError("fixture manifest identity/version is unsupported")
    if manifest["qualification_only"] is not True:
        raise FixtureManifestError("fixture manifest must remain qualification-only")
    if manifest["media_storage"] != "external-cache-only":
        raise FixtureManifestError("fixture media must remain in an external cache")
    fixture_status = _object(
        manifest["fixture_status"], frozenset(GATE_KEYS), "fixture_status"
    )
    for gate, status_value in fixture_status.items():
        if status_value not in FIXTURE_STATUSES:
            raise FixtureManifestError(f"fixture_status.{gate} has an unsupported status")
        if gate != "heif_decode" and status_value == "blocked-legal":
            raise FixtureManifestError("blocked-legal is reserved for HEIC/HEIF")
    _validate_execution_contract(manifest["candidate_execution_contract"])
    _validate_coverage(manifest["coverage_contract"])

    bindings: dict[str, tuple[str, int]] = {}
    licenses: dict[str, bool] = {}
    raw_licenses = _array(manifest["licenses"], "licenses", 128)
    for index, raw_license in enumerate(raw_licenses):
        license_id, approved = _validate_license(raw_license, index, bindings)
        if license_id in licenses:
            raise FixtureManifestError(f"duplicate license_id: {license_id}")
        licenses[license_id] = approved
    approved_licenses = {license_id for license_id, approved in licenses.items() if approved}

    generators: dict[str, dict[str, Any]] = {}
    raw_generators = _array(manifest["generators"], "generators", 128)
    for index, raw_generator in enumerate(raw_generators):
        generator_id, generator = _validate_generator(raw_generator, index, bindings)
        if generator_id in generators:
            raise FixtureManifestError(f"duplicate generator_id: {generator_id}")
        if generator["license_id"] not in licenses:
            raise FixtureManifestError(f"generator {generator_id!r} references an unknown license")
        generators[generator_id] = generator

    artifacts: dict[str, dict[str, Any]] = {}
    raw_artifacts = _array(manifest["artifacts"], "artifacts", 10_000)
    for index, raw_artifact in enumerate(raw_artifacts):
        artifact_id, artifact = _validate_artifact(raw_artifact, index, bindings)
        if artifact_id in artifacts:
            raise FixtureManifestError(f"duplicate artifact_id: {artifact_id}")
        if artifact["generator_id"] not in generators:
            raise FixtureManifestError(f"artifact {artifact_id!r} references an unknown generator")
        if artifact["license_id"] not in licenses:
            raise FixtureManifestError(f"artifact {artifact_id!r} references an unknown license")
        artifacts[artifact_id] = artifact

    coverage_observed = {
        gate: {"accepted": set(), "rejected": set()} for gate in GATE_KEYS
    }
    case_ids = set()
    accepted_pixel_cases: list[dict[str, Any]] = []
    raw_cases = _array(manifest["cases"], "cases", 5_000)
    for index, raw_case in enumerate(raw_cases):
        case_id, gate, disposition, classes, pixel_facts, input_pixel_facts = _validate_case(
            raw_case, index, artifacts, generators, approved_licenses
        )
        if case_id in case_ids:
            raise FixtureManifestError(f"duplicate case_id: {case_id}")
        case_ids.add(case_id)
        coverage_observed[gate][disposition].update(classes)
        if pixel_facts is not None or input_pixel_facts is not None:
            accepted_pixel_cases.append(raw_case)

    if not manifest["cases"] and any(
        status == "definition-complete" for status in fixture_status.values()
    ):
        raise FixtureManifestError(
            "an empty fixture manifest cannot claim a definition-complete lane"
        )
    for gate in GATE_KEYS:
        if fixture_status[gate] != "definition-complete":
            continue
        for disposition in ("accepted", "rejected"):
            required = set(COVERAGE[gate][disposition])
            if coverage_observed[gate][disposition] != required:
                missing = sorted(required.difference(coverage_observed[gate][disposition]))
                raise FixtureManifestError(
                    f"fixture_status.{gate} is definition-complete without full "
                    f"{disposition} coverage: missing {missing}"
                )
    if bindings:
        if artifact_root is None:
            raise FixtureManifestError("nonempty fixtures require an explicit external artifact root")
        resolved_root = _verify_external_root(artifact_root, bindings)
        _verify_raw_facts(resolved_root, accepted_pixel_cases, artifacts)
    elif artifact_root is not None:
        _verify_external_root(artifact_root, bindings)
    return manifest


def load_manifest(path: Path, *, artifact_root: Path | None = None) -> dict[str, Any]:
    try:
        data = read_verified_bytes(
            path,
            "fixture manifest",
            maximum=MAX_MANIFEST_BYTES,
        )
    except VerifiedFileError as error:
        raise FixtureManifestError(str(error)) from error
    return decode_manifest(data, artifact_root=artifact_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--artifact-root",
        type=Path,
        help="disjoint external root containing every pinned fixture/generator/license file",
    )
    arguments = parser.parse_args(argv)
    try:
        manifest = load_manifest(arguments.manifest, artifact_root=arguments.artifact_root)
    except FixtureManifestError as error:
        print(f"codec fixture validation failed: {error}", file=sys.stderr)
        return 1
    complete = [
        gate
        for gate, status_value in manifest["fixture_status"].items()
        if status_value == "definition-complete"
    ]
    print(
        f"valid {manifest['manifest_id']}: {len(manifest['cases'])} case(s), "
        f"definition-complete fixture lanes={complete}, qualification_only=true, "
        "candidate_execution_contracts=implemented, execution_runner=pending, "
        "promotion_eligible=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
