#!/usr/bin/env python3
"""Fail-closed validator for non-production codec candidate records."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.parse
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from verified_files import VerifiedFileError, open_verified_reader, read_verified_bytes


REGISTRY_ID = "bgd-codec-candidates-v1"
RECORD_HASH_CONTRACT = "bgd-canonical-json-v1"
PROMOTION_INTERLOCK_ID = "bgd-codec-promotion-interlock-v1"
REQUIRED_PAYLOAD_BRIDGES = (
    "candidate-run-attestation-registry-bridge",
    "fuzz-security-payload-registry-bridge",
    "human-legal-review-payload-registry-bridge",
    "target-package-payload-registry-bridge",
)
MAX_REGISTRY_BYTES = 8 * 1024 * 1024
MAX_EVIDENCE_BYTES = 64 * 1024 * 1024
MAX_CANDIDATES = 64
TARGETS = (
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
    "x86_64-pc-windows-msvc",
    "x86_64-unknown-linux-gnu",
)

_ID = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REVISION = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SEMVER = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+"
    r"(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?"
    r"(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$"
)
_PLACEHOLDER = re.compile(r"\b(?:example|placeholder|tbd|todo|unknown)\b", re.I)
_AVIF_COMPATIBLE_BRANDS = ("avif", "mif1", "miaf", "MA1A")

_REGISTRY_KEYS = frozenset(
    {
        "schema_version",
        "registry_id",
        "record_hash_contract",
        "release_runnable",
        "promotion_interlock",
        "candidates",
    }
)
_PROMOTION_INTERLOCK_KEYS = frozenset(
    {
        "interlock_id",
        "promotion_enabled",
        "evidence_payload_validation",
        "required_payload_bridges",
    }
)
_CANDIDATE_KEYS = frozenset(
    {
        "schema_version",
        "candidate_id",
        "record_sha256",
        "release_runnable",
        "promotion_state",
        "format_family",
        "capabilities",
        "source_components",
        "decode_contract",
        "encode_contract",
        "security_contract",
        "legal_reviews",
        "qualification_gates",
        "target_results",
        "blockers",
    }
)
_COMPONENT_KEYS = frozenset(
    {
        "component_id",
        "name",
        "role",
        "version",
        "source_url",
        "immutable_revision",
        "source_archive",
        "license_expression",
        "license_url",
        "required_build_options",
    }
)
_ARCHIVE_KEYS = frozenset({"url", "sha256", "size_bytes"})
_BINDING_KEYS = frozenset(
    {"evidence_id", "kind", "path", "sha256", "size_bytes"}
)
_DECODE_KEYS = frozenset(
    {
        "accepted_extensions",
        "accepted_major_brands",
        "compatible_brand_policy",
        "accepted_compatible_brands",
        "still_image_only",
        "rejected_features",
        "limits",
        "transforms",
        "alpha",
        "color",
    }
)
_LIMIT_KEYS = frozenset(
    {
        "max_encoded_bytes",
        "max_dimension",
        "max_pixels",
        "max_image_count",
        "max_item_count",
        "max_extent_count",
        "max_metadata_bytes",
        "max_rust_rgba_working_set_bytes",
    }
)
_TRANSFORM_KEYS = frozenset({"irot", "imir", "clap", "pasp", "application_order"})
_ALPHA_KEYS = frozenset(
    {"supported", "premultiplied_input", "output", "zero_alpha_rgb"}
)
_COLOR_KEYS = frozenset(
    {
        "icc_cicp_precedence",
        "malformed_profile_policy",
        "output_space",
        "hdr_policy",
        "wide_gamut_policy",
        "accepted_bit_depths",
        "chroma_formats",
        "range_modes",
        "matrix_coefficients",
        "rgb_conversion_backend_component_id",
        "deterministic_rgb_conversion",
    }
)
_ENCODE_KEYS = frozenset(
    {
        "backend_component_id",
        "input_contract",
        "bit_depth",
        "chroma_format",
        "range_mode",
        "quality_range",
        "alpha_quality",
        "speed",
        "thread_count",
        "deterministic",
        "metadata",
    }
)
_SECURITY_KEYS = frozenset(
    {
        "limits_checked_before_full_decode",
        "decode_during_header_probe",
        "requires_production_entrypoint_fuzzing",
        "required_sanitizers",
        "minimum_fuzz_seconds",
        "malformed_case_classes",
        "cve_review_cutoff",
    }
)
_LEGAL_KEYS = frozenset(
    {"code_license", "binary_redistribution", "patent", "notices"}
)
_LEGAL_GATE_KEYS = frozenset({"status", "reviewer", "evidence", "notes"})
_REVIEWER_KEYS = frozenset({"name", "affiliation", "contact", "review_date"})
_GATE_KEYS = frozenset({"status", "evidence", "notes"})
_QUALIFICATION_KEYS = frozenset(
    {
        "source_reproducibility",
        "decoder_contract",
        "malformed_input_security",
        "orientation_parity",
        "color_parity",
        "alpha_parity",
        "encode_roundtrip",
        "determinism",
        "package_smokes",
        "sbom_and_notices",
    }
)
_TARGET_KEYS = frozenset(
    {
        "target",
        "status",
        "linkage",
        "uses_system_codec",
        "runtime_plugin_loading",
        "network_during_build",
        "startup_network_observed",
        "build_evidence",
        "native_inventory_evidence",
        "package_smoke_evidence",
        "sbom_evidence",
        "notes",
    }
)
_BLOCKER_KEYS = frozenset({"blocker_id", "category", "owner", "action"})

_EVIDENCE_KINDS = frozenset(
    {
        "source-build-report",
        "license-review",
        "patent-review",
        "security-report",
        "fuzz-corpus-index",
        "cve-review",
        "parity-report",
        "roundtrip-report",
        "package-smoke-report",
        "native-inventory",
        "sbom",
        "notices",
    }
)
_LEGAL_EVIDENCE_KINDS = {
    "binary_redistribution": frozenset({"license-review"}),
    "code_license": frozenset({"license-review"}),
    "notices": frozenset({"notices"}),
    "patent": frozenset({"patent-review"}),
}
_QUALIFICATION_EVIDENCE_KINDS = {
    "alpha_parity": frozenset({"parity-report"}),
    "color_parity": frozenset({"parity-report"}),
    "decoder_contract": frozenset({"parity-report"}),
    "determinism": frozenset({"roundtrip-report"}),
    "encode_roundtrip": frozenset({"roundtrip-report"}),
    "malformed_input_security": frozenset(
        {"cve-review", "fuzz-corpus-index", "security-report"}
    ),
    "orientation_parity": frozenset({"parity-report"}),
    "package_smokes": frozenset({"package-smoke-report"}),
    "sbom_and_notices": frozenset({"notices", "sbom"}),
    "source_reproducibility": frozenset({"source-build-report"}),
}
_TARGET_EVIDENCE_KINDS = {
    "build_evidence": frozenset({"source-build-report"}),
    "native_inventory_evidence": frozenset({"native-inventory"}),
    "package_smoke_evidence": frozenset({"package-smoke-report"}),
    "sbom_evidence": frozenset({"sbom"}),
}
_GATE_STATUSES = frozenset({"pending", "passed", "failed", "blocked", "not-applicable"})
_LEGAL_STATUSES = frozenset({"pending", "passed", "failed", "blocked"})
_REQUIRED_REJECTIONS = frozenset(
    {"image-sequence", "grid", "gain-map", "sample-transform"}
)
_REQUIRED_MALFORMED = frozenset(
    {
        "truncated-input",
        "oversized-declaration",
        "invalid-offset",
        "cyclic-properties",
        "excessive-item-count",
        "metadata-bomb",
    }
)


class CodecRegistryError(RuntimeError):
    """Raised when a candidate registry or its evidence fails closed."""


def _reject_constant(value: str) -> None:
    raise CodecRegistryError(f"registry contains invalid JSON number {value}")


def _reject_float(value: str) -> None:
    raise CodecRegistryError(f"registry must not contain floating-point number {value}")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CodecRegistryError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _exact_keys(value: Any, expected: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CodecRegistryError(f"{label} must be an object")
    missing = sorted(expected.difference(value))
    extra = sorted(set(value).difference(expected))
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {missing}")
        if extra:
            details.append(f"unexpected {extra}")
        raise CodecRegistryError(f"{label} has invalid fields: {', '.join(details)}")
    return value


def _text(value: Any, label: str, *, minimum: int = 1) -> str:
    if not isinstance(value, str) or len(value.strip()) < minimum:
        raise CodecRegistryError(f"{label} must contain at least {minimum} characters")
    if any(ord(character) < 32 for character in value):
        raise CodecRegistryError(f"{label} contains a control character")
    return value.strip()


def _substantive(value: Any, label: str, *, minimum: int = 20) -> str:
    result = _text(value, label, minimum=minimum)
    if len(result.split()) < 4:
        raise CodecRegistryError(f"{label} must be substantive")
    return result


def _not_placeholder(value: Any, label: str, *, minimum: int = 3) -> str:
    result = _text(value, label, minimum=minimum)
    if _PLACEHOLDER.search(result):
        raise CodecRegistryError(f"{label} must not be placeholder text")
    return result


def _identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise CodecRegistryError(f"{label} must be a lowercase ASCII identifier")
    return value


def _sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise CodecRegistryError(f"{label} must be a lowercase SHA-256")
    return value


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value < minimum
        or value > maximum
    ):
        raise CodecRegistryError(f"{label} must be an integer in {minimum}..={maximum}")
    return value


def _https_url(value: Any, label: str) -> str:
    url = _text(value, label)
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise CodecRegistryError(
            f"{label} must be a credential-free HTTPS URL without a fragment"
        )
    return url


def _relative_path(value: Any, label: str) -> str:
    path = _text(value, label)
    if "\\" in path or "\x00" in path or ":" in path:
        raise CodecRegistryError(f"{label} contains an unsafe path character")
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise CodecRegistryError(f"{label} contains an unsafe path component")
    if PurePosixPath(path).is_absolute():
        raise CodecRegistryError(f"{label} must be relative")
    return path


def _string_list(
    value: Any,
    label: str,
    *,
    allowed: frozenset[str] | None = None,
    minimum: int = 1,
) -> list[str]:
    if not isinstance(value, list) or len(value) < minimum:
        raise CodecRegistryError(f"{label} must be an array with at least {minimum} item(s)")
    result = []
    for index, item in enumerate(value):
        text = _text(item, f"{label}[{index}]")
        if allowed is not None and text not in allowed:
            raise CodecRegistryError(f"{label}[{index}] is unsupported: {text!r}")
        result.append(text)
    if result != sorted(set(result)):
        raise CodecRegistryError(f"{label} must be sorted and unique")
    return result


def build_option_semantic_key(option: str) -> str:
    """Return the setting affected by one CMake or Meson configure option.

    Qualification records describe the *effective* configure state. Equivalent
    spellings therefore share a key so a later alias cannot silently override an
    earlier candidate-required value.
    """

    if option != option.strip():
        raise ValueError("configure options must not have surrounding whitespace")

    if option.startswith("--"):
        if "=" not in option or option.endswith("="):
            raise ValueError("Meson long configure options must use --NAME=VALUE")
        raw_key, _ = option[2:].split("=", 1)
        if not raw_key or not re.fullmatch(r"[a-z][a-z0-9-]*", raw_key):
            raise ValueError("Meson long configure-option names must be lowercase")
        return f"setting:{raw_key.replace('-', '_')}"

    if option.startswith("-D"):
        definition = option[2:]
        if "=" not in definition:
            raise ValueError("-D configure options must use KEY[:TYPE]=VALUE")
        raw_key, _ = definition.split("=", 1)
        key = raw_key.split(":", 1)[0]
        if not key:
            raise ValueError("-D configure options must name a key")
        return f"setting:{key}"

    if option.startswith("-U"):
        key = option[2:]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(
                "CMake -U configure options must use one literal -UKEY; "
                "globbing expressions are forbidden"
            )
        return f"setting:{key}"

    for flag, setting in (
        ("-G", "cmake-generator"),
        ("-A", "cmake-platform"),
        ("-T", "cmake-toolset"),
    ):
        if option.startswith(flag):
            value = option[len(flag) :]
            if value.startswith("="):
                value = value[1:]
            if not value:
                raise ValueError(f"CMake {flag} configure options must include a value")
            return f"setting:{setting}"

    key = option.split("=", 1)[0]
    if not key:
        raise ValueError("configure options must name a key")
    return f"option:{key}"


def _date(value: Any, label: str) -> str:
    text = _text(value, label)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as error:
        raise CodecRegistryError(f"{label} must be a real YYYY-MM-DD date") from error
    if parsed.isoformat() != text or parsed > date.today():
        raise CodecRegistryError(f"{label} must be a real nonfuture YYYY-MM-DD date")
    return text


def canonical_candidate_bytes(candidate: dict[str, Any]) -> bytes:
    payload = dict(candidate)
    payload.pop("record_sha256", None)
    return json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def record_sha256(candidate: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_candidate_bytes(candidate)).hexdigest()


def _validate_binding(
    value: Any,
    label: str,
    bindings: dict[str, tuple[str, str, int, str]],
) -> None:
    binding = _exact_keys(value, _BINDING_KEYS, label)
    evidence_id = _identifier(binding["evidence_id"], f"{label}.evidence_id")
    kind = binding["kind"]
    if kind not in _EVIDENCE_KINDS:
        raise CodecRegistryError(f"{label}.kind is unsupported: {kind!r}")
    path = _relative_path(binding["path"], f"{label}.path")
    digest = _sha256(binding["sha256"], f"{label}.sha256")
    size = _integer(binding["size_bytes"], f"{label}.size_bytes", 1, MAX_EVIDENCE_BYTES)
    identity = (path, digest, size, kind)
    previous = bindings.setdefault(evidence_id, identity)
    if previous != identity:
        raise CodecRegistryError(
            f"evidence_id {evidence_id!r} is reused with a different identity"
        )


def _validate_evidence_list(
    value: Any,
    label: str,
    bindings: dict[str, tuple[str, str, int, str]],
) -> list[Any]:
    if not isinstance(value, list) or len(value) > 64:
        raise CodecRegistryError(f"{label} must be a bounded evidence array")
    for index, binding in enumerate(value):
        _validate_binding(binding, f"{label}[{index}]", bindings)
    return value


def _require_exact_evidence_kinds(
    evidence: list[Any],
    label: str,
    required_kinds: frozenset[str],
) -> None:
    """Require every semantic evidence class, with no unrelated substitutes."""

    actual_kinds = {binding["kind"] for binding in evidence}
    if actual_kinds == required_kinds:
        return
    details = []
    missing = sorted(required_kinds.difference(actual_kinds))
    unexpected = sorted(actual_kinds.difference(required_kinds))
    if missing:
        details.append(f"missing {missing}")
    if unexpected:
        details.append(f"unexpected {unexpected}")
    raise CodecRegistryError(
        f"{label} has invalid evidence kinds: {', '.join(details)}; "
        f"required exactly {sorted(required_kinds)}"
    )


def _validate_component(value: Any, label: str) -> str:
    component = _exact_keys(value, _COMPONENT_KEYS, label)
    component_id = _identifier(component["component_id"], f"{label}.component_id")
    _not_placeholder(component["name"], f"{label}.name")
    _identifier(component["role"], f"{label}.role")
    if not isinstance(component["version"], str) or not _SEMVER.fullmatch(component["version"]):
        raise CodecRegistryError(f"{label}.version must be SemVer")
    _https_url(component["source_url"], f"{label}.source_url")
    if not isinstance(component["immutable_revision"], str) or not _REVISION.fullmatch(
        component["immutable_revision"]
    ):
        raise CodecRegistryError(f"{label}.immutable_revision must be 40 or 64 hex")
    archive = _exact_keys(component["source_archive"], _ARCHIVE_KEYS, f"{label}.source_archive")
    _https_url(archive["url"], f"{label}.source_archive.url")
    _sha256(archive["sha256"], f"{label}.source_archive.sha256")
    _integer(archive["size_bytes"], f"{label}.source_archive.size_bytes", 1, 2**31)
    _not_placeholder(component["license_expression"], f"{label}.license_expression")
    _https_url(component["license_url"], f"{label}.license_url")
    required_options = _string_list(
        component["required_build_options"],
        f"{label}.required_build_options",
    )
    try:
        option_keys = [
            build_option_semantic_key(option) for option in required_options
        ]
    except ValueError as error:
        raise CodecRegistryError(
            f"{label}.required_build_options is invalid: {error}"
        ) from error
    if len(option_keys) != len(set(option_keys)):
        raise CodecRegistryError(
            f"{label}.required_build_options contains conflicting option keys"
        )
    return component_id


def _validate_decode(value: Any, family: str, component_ids: set[str]) -> None:
    decode = _exact_keys(value, _DECODE_KEYS, "decode_contract")
    extensions = _string_list(decode["accepted_extensions"], "decode_contract.accepted_extensions")
    expected_extensions = ["avif"] if family == "avif" else ["heic", "heif"]
    if extensions != expected_extensions:
        raise CodecRegistryError(
            f"decode_contract.accepted_extensions must be {expected_extensions!r}"
        )
    brands = _string_list(decode["accepted_major_brands"], "decode_contract.accepted_major_brands")
    if any(len(brand) != 4 or not brand.isascii() or not brand.isprintable() for brand in brands):
        raise CodecRegistryError("accepted major brands must be printable four-character codes")
    if decode["compatible_brand_policy"] != "allowlist-only":
        raise CodecRegistryError("compatible_brand_policy must be allowlist-only")
    compatible_brands = decode["accepted_compatible_brands"]
    if not isinstance(compatible_brands, list) or not compatible_brands:
        raise CodecRegistryError(
            "decode_contract.accepted_compatible_brands must be a nonempty ordered array"
        )
    observed_compatible_brands: list[str] = []
    for index, brand in enumerate(compatible_brands):
        text = _text(
            brand,
            f"decode_contract.accepted_compatible_brands[{index}]",
        )
        if len(text) != 4 or not text.isascii() or not text.isprintable():
            raise CodecRegistryError(
                "accepted compatible brands must be printable four-character codes"
            )
        observed_compatible_brands.append(text)
    if len(observed_compatible_brands) != len(set(observed_compatible_brands)):
        raise CodecRegistryError("accepted compatible brands must be unique")
    if family == "avif" and tuple(observed_compatible_brands) != _AVIF_COMPATIBLE_BRANDS:
        raise CodecRegistryError(
            "the AVIF compatible-brand allowlist must be exactly ordered as "
            f"{list(_AVIF_COMPATIBLE_BRANDS)!r}"
        )
    if decode["still_image_only"] is not True:
        raise CodecRegistryError("still_image_only must be true")
    rejected = set(_string_list(decode["rejected_features"], "decode_contract.rejected_features"))
    missing_rejections = sorted(_REQUIRED_REJECTIONS.difference(rejected))
    if missing_rejections:
        raise CodecRegistryError(f"decode contract does not reject {missing_rejections}")

    limits = _exact_keys(decode["limits"], _LIMIT_KEYS, "decode_contract.limits")
    bounds = {
        "max_encoded_bytes": 1_073_741_824,
        "max_dimension": 65_535,
        "max_pixels": 150_000_000,
        "max_image_count": 1,
        "max_item_count": 100_000,
        "max_extent_count": 1_000_000,
        "max_metadata_bytes": 64 * 1024 * 1024,
        "max_rust_rgba_working_set_bytes": 1_500_000_000,
    }
    for key, maximum in bounds.items():
        _integer(limits[key], f"decode_contract.limits.{key}", 1, maximum)
    if limits["max_image_count"] != 1:
        raise CodecRegistryError("the initial still-image contract must allow exactly one image")

    transforms = _exact_keys(decode["transforms"], _TRANSFORM_KEYS, "decode_contract.transforms")
    if transforms["irot"] != "apply-once" or transforms["imir"] != "apply-once":
        raise CodecRegistryError("irot and imir must each be applied exactly once")
    if transforms["clap"] not in {"reject", "apply-once-before-orientation"}:
        raise CodecRegistryError("decode_contract.transforms.clap is unsupported")
    if transforms["pasp"] not in {
        "reject",
        "reject-non-square",
        "apply-once-before-orientation",
    }:
        raise CodecRegistryError("decode_contract.transforms.pasp is unsupported")
    rejects_pasp = "pixel-aspect-ratio" in rejected
    if (transforms["pasp"] == "reject") != rejects_pasp:
        raise CodecRegistryError(
            "pasp policy and rejected_features.pixel-aspect-ratio disagree"
        )
    _identifier(transforms["application_order"], "decode_contract.transforms.application_order")

    alpha = _exact_keys(decode["alpha"], _ALPHA_KEYS, "decode_contract.alpha")
    if not isinstance(alpha["supported"], bool):
        raise CodecRegistryError("decode_contract.alpha.supported must be boolean")
    if alpha["supported"]:
        if alpha["premultiplied_input"] not in {"reject", "unpremultiply-to-straight"}:
            raise CodecRegistryError("premultiplied alpha must be rejected or unpremultiplied")
        if alpha["output"] != "straight-rgba8":
            raise CodecRegistryError("supported alpha output must be straight-rgba8")
        if alpha["zero_alpha_rgb"] != "preserve-unassociated":
            raise CodecRegistryError("alpha-zero RGB must preserve unassociated source samples")
    elif (
        alpha["premultiplied_input"] != "reject"
        or alpha["output"] != "opaque-rgb8"
        or alpha["zero_alpha_rgb"] != "not-applicable"
    ):
        raise CodecRegistryError("unsupported alpha must use the explicit opaque contract")

    color = _exact_keys(decode["color"], _COLOR_KEYS, "decode_contract.color")
    if color["icc_cicp_precedence"] not in {
        "icc-first",
        "cicp-first",
        "reject-both-present",
        "reject-any-icc",
    }:
        raise CodecRegistryError("ICC/CICP precedence must be explicit")
    rejects_any_icc = "icc-profile" in rejected
    if (color["icc_cicp_precedence"] == "reject-any-icc") != rejects_any_icc:
        raise CodecRegistryError(
            "ICC policy and rejected_features.icc-profile disagree"
        )
    if color["malformed_profile_policy"] != "reject":
        raise CodecRegistryError("malformed color profiles must be rejected")
    if color["output_space"] != "srgb" or color["hdr_policy"] != "reject":
        raise CodecRegistryError("the initial output contract is SDR sRGB only")
    if color["wide_gamut_policy"] not in {"reject", "convert-to-srgb"}:
        raise CodecRegistryError("wide-gamut policy must reject or convert to sRGB")
    depths = color["accepted_bit_depths"]
    if depths != [8]:
        raise CodecRegistryError("the initial qualified bit-depth contract must be exactly [8]")
    _string_list(
        color["chroma_formats"],
        "decode_contract.color.chroma_formats",
        allowed=frozenset({"monochrome", "yuv420", "yuv422", "yuv444"}),
    )
    _string_list(
        color["range_modes"],
        "decode_contract.color.range_modes",
        allowed=frozenset({"full", "limited"}),
    )
    _string_list(color["matrix_coefficients"], "decode_contract.color.matrix_coefficients")
    backend = _identifier(
        color["rgb_conversion_backend_component_id"],
        "decode_contract.color.rgb_conversion_backend_component_id",
    )
    if backend not in component_ids:
        raise CodecRegistryError("RGB conversion backend does not name a source component")
    if color["deterministic_rgb_conversion"] is not True:
        raise CodecRegistryError("RGB conversion must be deterministic")


def _validate_encode(value: Any, has_encode: bool, family: str, component_ids: set[str]) -> None:
    if not has_encode:
        if value is not None:
            raise CodecRegistryError("encode_contract must be null without encode capability")
        return
    if family != "avif":
        raise CodecRegistryError("HEIC/HEIF encoding is outside the current product contract")
    encode = _exact_keys(value, _ENCODE_KEYS, "encode_contract")
    backend = _identifier(encode["backend_component_id"], "encode_contract.backend_component_id")
    if backend not in component_ids:
        raise CodecRegistryError("encoder backend does not name a source component")
    expected = {
        "input_contract": "rgba8-srgb-straight-alpha",
        "bit_depth": 8,
        "chroma_format": "yuv444",
        "range_mode": "full",
        "deterministic": True,
        "metadata": "strip",
    }
    for key, expected_value in expected.items():
        if encode[key] != expected_value:
            raise CodecRegistryError(f"encode_contract.{key} must be {expected_value!r}")
    quality_range = _exact_keys(
        encode["quality_range"],
        frozenset({"minimum", "maximum"}),
        "encode_contract.quality_range",
    )
    if quality_range != {"minimum": 1, "maximum": 100}:
        raise CodecRegistryError("encode color quality must expose the complete 1..=100 range")
    if encode["alpha_quality"] != 100:
        raise CodecRegistryError("encode_contract.alpha_quality must be exactly 100")
    _integer(encode["speed"], "encode_contract.speed", 0, 10)
    _integer(encode["thread_count"], "encode_contract.thread_count", 1, 64)


def _validate_security(value: Any) -> None:
    security = _exact_keys(value, _SECURITY_KEYS, "security_contract")
    if security["limits_checked_before_full_decode"] is not True:
        raise CodecRegistryError("allocation limits must be checked before full decode")
    if security["decode_during_header_probe"] is not False:
        raise CodecRegistryError("header probing must not perform an unbounded decode")
    if security["requires_production_entrypoint_fuzzing"] is not True:
        raise CodecRegistryError(
            "the security contract must require production-entrypoint fuzzing"
        )
    sanitizers = _string_list(
        security["required_sanitizers"],
        "security_contract.required_sanitizers",
        allowed=frozenset({"address", "memory", "undefined"}),
    )
    if not {"address", "undefined"}.issubset(sanitizers):
        raise CodecRegistryError("address and undefined sanitizers are mandatory")
    _integer(security["minimum_fuzz_seconds"], "security_contract.minimum_fuzz_seconds", 1, 31_536_000)
    cases = set(_string_list(security["malformed_case_classes"], "security_contract.malformed_case_classes"))
    missing = sorted(_REQUIRED_MALFORMED.difference(cases))
    if missing:
        raise CodecRegistryError(f"malformed-input contract is missing {missing}")
    _date(security["cve_review_cutoff"], "security_contract.cve_review_cutoff")


def _validate_reviewer(value: Any, label: str) -> None:
    reviewer = _exact_keys(value, _REVIEWER_KEYS, label)
    name = _not_placeholder(reviewer["name"], f"{label}.name", minimum=5)
    if len(name.split()) < 2:
        raise CodecRegistryError(f"{label}.name must name an individual")
    _not_placeholder(reviewer["affiliation"], f"{label}.affiliation")
    contact = _text(reviewer["contact"], f"{label}.contact")
    parsed = urllib.parse.urlsplit(contact)
    if not (
        (parsed.scheme == "mailto" and "@" in parsed.path and not parsed.query and not parsed.fragment)
        or (
            parsed.scheme == "https"
            and parsed.netloc
            and parsed.username is None
            and parsed.password is None
            and not parsed.fragment
        )
    ):
        raise CodecRegistryError(f"{label}.contact must be mailto or credential-free HTTPS")
    _date(reviewer["review_date"], f"{label}.review_date")


def _validate_legal_gate(
    value: Any,
    label: str,
    bindings: dict[str, tuple[str, str, int, str]],
    required_kinds: frozenset[str],
) -> str:
    gate = _exact_keys(value, _LEGAL_GATE_KEYS, label)
    status = gate["status"]
    if status not in _LEGAL_STATUSES:
        raise CodecRegistryError(f"{label}.status is unsupported")
    evidence = _validate_evidence_list(gate["evidence"], f"{label}.evidence", bindings)
    _substantive(gate["notes"], f"{label}.notes")
    if status in {"passed", "failed"}:
        if gate["reviewer"] is None or not evidence:
            raise CodecRegistryError(f"{label} {status} requires a named review and evidence")
        _validate_reviewer(gate["reviewer"], f"{label}.reviewer")
    elif gate["reviewer"] is not None:
        _validate_reviewer(gate["reviewer"], f"{label}.reviewer")
    if status == "passed":
        _require_exact_evidence_kinds(evidence, f"{label}.evidence", required_kinds)
    return status


def _validate_gate(
    value: Any,
    label: str,
    bindings: dict[str, tuple[str, str, int, str]],
    required_kinds: frozenset[str],
) -> str:
    gate = _exact_keys(value, _GATE_KEYS, label)
    status = gate["status"]
    if status not in _GATE_STATUSES:
        raise CodecRegistryError(f"{label}.status is unsupported")
    evidence = _validate_evidence_list(gate["evidence"], f"{label}.evidence", bindings)
    _substantive(gate["notes"], f"{label}.notes")
    if status == "passed" and not evidence:
        raise CodecRegistryError(f"{label} passed without content-addressed evidence")
    if status == "passed":
        _require_exact_evidence_kinds(evidence, f"{label}.evidence", required_kinds)
    if status == "not-applicable" and evidence:
        raise CodecRegistryError(f"{label} not-applicable must not carry evidence")
    return status


def _validate_target(
    value: Any,
    label: str,
    bindings: dict[str, tuple[str, str, int, str]],
) -> tuple[str, str]:
    target = _exact_keys(value, _TARGET_KEYS, label)
    triple = target["target"]
    if triple not in TARGETS:
        raise CodecRegistryError(f"{label}.target is unsupported")
    status = target["status"]
    if status not in {"pending", "passed", "failed", "blocked"}:
        raise CodecRegistryError(f"{label}.status is unsupported")
    if target["linkage"] not in {"static", "shared"}:
        raise CodecRegistryError(f"{label}.linkage must be static or shared")
    if target["uses_system_codec"] is not False:
        raise CodecRegistryError(f"{label} must not use an operating-system codec")
    if target["runtime_plugin_loading"] is not False:
        raise CodecRegistryError(f"{label} must disable runtime codec plugins")
    for key in ("network_during_build", "startup_network_observed"):
        if target[key] is not None and not isinstance(target[key], bool):
            raise CodecRegistryError(f"{label}.{key} must be boolean or null")
    evidence_lists = {
        key: _validate_evidence_list(target[key], f"{label}.{key}", bindings)
        for key in _TARGET_EVIDENCE_KINDS
    }
    _substantive(target["notes"], f"{label}.notes")
    if status == "passed":
        if target["network_during_build"] is not False:
            raise CodecRegistryError(f"{label} passed without an offline build")
        if target["startup_network_observed"] is not False:
            raise CodecRegistryError(f"{label} passed without a no-startup-network result")
        if any(not evidence for evidence in evidence_lists.values()):
            raise CodecRegistryError(f"{label} passed without every target evidence class")
        for key, required_kinds in _TARGET_EVIDENCE_KINDS.items():
            _require_exact_evidence_kinds(
                evidence_lists[key], f"{label}.{key}", required_kinds
            )
    return triple, status


def _verify_evidence(
    root: Path,
    evidence_id: str,
    identity: tuple[str, str, int, str],
) -> None:
    path, expected_hash, expected_size, _kind = identity
    try:
        root = root.resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError) as error:
        raise CodecRegistryError(f"cannot resolve evidence root: {error}") from error
    candidate = root.joinpath(*PurePosixPath(path).parts)
    current = root
    for part in PurePosixPath(path).parts:
        current /= part
        if current.is_symlink():
            raise CodecRegistryError(f"evidence {evidence_id!r} must not use symlinks")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        raise CodecRegistryError(f"cannot resolve evidence {evidence_id!r}: {error}") from error
    try:
        with open_verified_reader(
            candidate,
            f"evidence {evidence_id!r}",
            maximum=MAX_EVIDENCE_BYTES,
            minimum=1,
            expected_size=expected_size,
            expected_sha256=expected_hash,
        ):
            pass
    except VerifiedFileError as error:
        raise CodecRegistryError(str(error)) from error


def _validate_candidate(
    value: Any,
    bindings: dict[str, tuple[str, str, int, str]],
    *,
    promotion_enabled: bool,
) -> str:
    candidate = _exact_keys(value, _CANDIDATE_KEYS, "candidate")
    if candidate["schema_version"] != 1:
        raise CodecRegistryError("candidate.schema_version must be 1")
    candidate_id = _identifier(candidate["candidate_id"], "candidate.candidate_id")
    _sha256(candidate["record_sha256"], "candidate.record_sha256")
    if candidate["release_runnable"] is not False:
        raise CodecRegistryError("codec candidates are never release-runnable")
    state = candidate["promotion_state"]
    if state not in {
        "research-only",
        "qualification-incomplete",
        "blocked-legal",
        "rejected",
        "promotion-ready",
    }:
        raise CodecRegistryError("candidate.promotion_state is unsupported")
    family = candidate["format_family"]
    if family not in {"avif", "heif-hevc"}:
        raise CodecRegistryError("candidate.format_family is unsupported")
    capabilities = _string_list(
        candidate["capabilities"],
        "candidate.capabilities",
        allowed=frozenset({"decode", "encode"}),
    )
    if "decode" not in capabilities:
        raise CodecRegistryError("every initial codec candidate must include decode")
    if family == "heif-hevc" and "encode" in capabilities:
        raise CodecRegistryError("HEIC/HEIF encoding is not a current candidate capability")

    components = candidate["source_components"]
    if not isinstance(components, list) or not components or len(components) > 32:
        raise CodecRegistryError("candidate.source_components must be a bounded nonempty array")
    component_ids = set()
    for index, component in enumerate(components):
        component_id = _validate_component(component, f"source_components[{index}]")
        if component_id in component_ids:
            raise CodecRegistryError(f"duplicate source component: {component_id}")
        component_ids.add(component_id)

    _validate_decode(candidate["decode_contract"], family, component_ids)
    has_encode = "encode" in capabilities
    _validate_encode(candidate["encode_contract"], has_encode, family, component_ids)
    _validate_security(candidate["security_contract"])

    legal = _exact_keys(candidate["legal_reviews"], _LEGAL_KEYS, "legal_reviews")
    legal_statuses = {
        key: _validate_legal_gate(
            legal[key],
            f"legal_reviews.{key}",
            bindings,
            _LEGAL_EVIDENCE_KINDS[key],
        )
        for key in sorted(_LEGAL_KEYS)
    }
    gates = _exact_keys(
        candidate["qualification_gates"], _QUALIFICATION_KEYS, "qualification_gates"
    )
    gate_statuses = {
        key: _validate_gate(
            gates[key],
            f"qualification_gates.{key}",
            bindings,
            _QUALIFICATION_EVIDENCE_KINDS[key],
        )
        for key in sorted(_QUALIFICATION_KEYS)
    }
    for encode_gate in ("encode_roundtrip", "determinism"):
        expected_na = not has_encode
        is_na = gate_statuses[encode_gate] == "not-applicable"
        if expected_na != is_na:
            raise CodecRegistryError(
                f"qualification_gates.{encode_gate} applicability disagrees with capabilities"
            )

    results = candidate["target_results"]
    if not isinstance(results, list) or len(results) != len(TARGETS):
        raise CodecRegistryError("target_results must contain exactly four target records")
    target_statuses: dict[str, str] = {}
    for index, result in enumerate(results):
        triple, target_status = _validate_target(result, f"target_results[{index}]", bindings)
        if triple in target_statuses:
            raise CodecRegistryError(f"duplicate target result: {triple}")
        target_statuses[triple] = target_status
    if tuple(sorted(target_statuses)) != TARGETS:
        raise CodecRegistryError("target_results does not cover the exact release matrix")
    all_targets_passed = all(status == "passed" for status in target_statuses.values())
    if (gate_statuses["package_smokes"] == "passed") != all_targets_passed:
        raise CodecRegistryError("package_smokes status must agree with all target results")

    blockers = candidate["blockers"]
    if not isinstance(blockers, list) or len(blockers) > 64:
        raise CodecRegistryError("candidate.blockers must be a bounded array")
    blocker_ids = set()
    for index, raw_blocker in enumerate(blockers):
        blocker = _exact_keys(raw_blocker, _BLOCKER_KEYS, f"blockers[{index}]")
        blocker_id = _identifier(blocker["blocker_id"], f"blockers[{index}].blocker_id")
        if blocker_id in blocker_ids:
            raise CodecRegistryError(f"duplicate blocker_id: {blocker_id}")
        blocker_ids.add(blocker_id)
        if blocker["category"] not in {"source", "legal", "security", "contract", "parity", "packaging"}:
            raise CodecRegistryError(f"blockers[{index}].category is unsupported")
        _identifier(blocker["owner"], f"blockers[{index}].owner")
        _substantive(blocker["action"], f"blockers[{index}].action", minimum=24)

    every_gate_passed = all(status == "passed" for status in gate_statuses.values())
    every_legal_passed = all(status == "passed" for status in legal_statuses.values())
    if not has_encode:
        every_gate_passed = all(
            status == "passed" or (key in {"encode_roundtrip", "determinism"} and status == "not-applicable")
            for key, status in gate_statuses.items()
        )
    if state == "promotion-ready":
        if not promotion_enabled:
            raise CodecRegistryError(
                "promotion-ready is disabled by the registry promotion interlock: "
                "evidence payload schemas are not yet cross-validated through every "
                "required registry bridge"
            )
        if not every_gate_passed or not every_legal_passed or not all_targets_passed or blockers:
            raise CodecRegistryError(
                "promotion-ready requires every gate/target/legal review and no blockers"
            )
    else:
        if not blockers:
            raise CodecRegistryError("an incomplete, blocked, or rejected candidate must name a blocker")
        if state == "blocked-legal" and "blocked" not in legal_statuses.values():
            raise CodecRegistryError("blocked-legal requires a blocked legal review")
        if state == "rejected" and "failed" not in (*legal_statuses.values(), *gate_statuses.values(), *target_statuses.values()):
            raise CodecRegistryError("rejected requires a failed gate, legal review, or target")

    actual_record_hash = record_sha256(candidate)
    if candidate["record_sha256"] != actual_record_hash:
        raise CodecRegistryError(
            f"candidate {candidate_id!r} record hash mismatch: expected {actual_record_hash}"
        )
    return candidate_id


def _validate_promotion_interlock(value: Any) -> bool:
    interlock = _exact_keys(
        value, _PROMOTION_INTERLOCK_KEYS, "registry.promotion_interlock"
    )
    if interlock["interlock_id"] != PROMOTION_INTERLOCK_ID:
        raise CodecRegistryError(
            "registry.promotion_interlock.interlock_id is unsupported"
        )
    if interlock["promotion_enabled"] is not False:
        raise CodecRegistryError(
            "registry v1 promotion must remain disabled until evidence payload "
            "schemas and every registry bridge are implemented"
        )
    if interlock["evidence_payload_validation"] != "incomplete":
        raise CodecRegistryError(
            "registry v1 evidence_payload_validation must remain incomplete"
        )
    bridges = _string_list(
        interlock["required_payload_bridges"],
        "registry.promotion_interlock.required_payload_bridges",
        allowed=frozenset(REQUIRED_PAYLOAD_BRIDGES),
        minimum=len(REQUIRED_PAYLOAD_BRIDGES),
    )
    if tuple(bridges) != REQUIRED_PAYLOAD_BRIDGES:
        raise CodecRegistryError(
            "registry.promotion_interlock.required_payload_bridges must contain "
            "the exact v1 bridge set"
        )
    return False


def decode_registry(data: bytes, *, evidence_root: Path) -> dict[str, Any]:
    if len(data) > MAX_REGISTRY_BYTES:
        raise CodecRegistryError("codec registry exceeds its byte limit")
    try:
        registry = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
            parse_float=_reject_float,
        )
    except UnicodeDecodeError as error:
        raise CodecRegistryError(f"codec registry is not UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise CodecRegistryError(f"cannot parse codec registry: {error}") from error
    registry = _exact_keys(registry, _REGISTRY_KEYS, "registry")
    if registry["schema_version"] != 1:
        raise CodecRegistryError("registry.schema_version must be 1")
    if registry["registry_id"] != REGISTRY_ID:
        raise CodecRegistryError("registry.registry_id is unsupported")
    if registry["record_hash_contract"] != RECORD_HASH_CONTRACT:
        raise CodecRegistryError("registry.record_hash_contract is unsupported")
    if registry["release_runnable"] is not False:
        raise CodecRegistryError("the qualification registry is never release-runnable")
    promotion_enabled = _validate_promotion_interlock(
        registry["promotion_interlock"]
    )
    candidates = registry["candidates"]
    if not isinstance(candidates, list) or len(candidates) > MAX_CANDIDATES:
        raise CodecRegistryError("registry.candidates must be a bounded array")
    bindings: dict[str, tuple[str, str, int, str]] = {}
    candidate_ids = set()
    for candidate in candidates:
        candidate_id = _validate_candidate(
            candidate, bindings, promotion_enabled=promotion_enabled
        )
        if candidate_id in candidate_ids:
            raise CodecRegistryError(f"duplicate candidate_id: {candidate_id}")
        candidate_ids.add(candidate_id)
    for evidence_id, identity in sorted(bindings.items()):
        _verify_evidence(evidence_root, evidence_id, identity)
    return registry


def load_registry(path: Path, *, evidence_root: Path | None = None) -> dict[str, Any]:
    try:
        data = read_verified_bytes(
            path,
            "codec registry",
            maximum=MAX_REGISTRY_BYTES,
        )
    except VerifiedFileError as error:
        raise CodecRegistryError(str(error)) from error
    root = evidence_root if evidence_root is not None else path.parent
    return decode_registry(data, evidence_root=root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument(
        "--evidence-root",
        type=Path,
        help="immutable evidence-bundle root (defaults to the registry directory)",
    )
    arguments = parser.parse_args(argv)
    try:
        registry = load_registry(arguments.registry, evidence_root=arguments.evidence_root)
    except CodecRegistryError as error:
        print(f"codec registry validation failed: {error}", file=sys.stderr)
        return 1
    print(
        f"valid {registry['registry_id']}: {len(registry['candidates'])} "
        "qualification-only candidate(s), release_runnable=false, "
        "promotion_enabled=false, evidence_payload_validation=incomplete"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
