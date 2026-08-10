#!/usr/bin/env python3
"""Validate content-addressed codec run descriptors and result attestations.

This is diagnostic-only qualification plumbing. It does not execute a codec, make a
candidate runnable, or emit promotion-eligible evidence. V1 remains locked until the
registry, runner, and payload-bridge contracts are completed in a reviewed revision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import validate_fixture_manifest as fixture_validator
import validate_registry as registry_validator
from codec_candidate_contract_v1 import (
    CANDIDATE_CONTRACT_ID,
    candidate_contract_sha256,
)
from verified_files import VerifiedFileError, open_verified_reader, read_verified_bytes


DESCRIPTOR_ID = "bgd-codec-qualification-run-v1"
ATTESTATION_ID = "bgd-codec-result-attestation-v1"
FIXTURE_ROOT_CONTRACT = "bgd-codec-fixture-artifact-root-v1"
TOOLCHAIN_CONTRACT_ID = "bgd-codec-toolchain-v1"
COMPONENT_REQUIRED_BUILD_OPTIONS_CONTRACT = (
    "bgd-codec-component-required-build-options-v1"
)
COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT = (
    "bgd-codec-complete-effective-build-options-v1"
)
RUNTIME_CONTRACT_ID = "bgd-codec-runtime-binding-v1"
OPTIONS_CONTRACT_ID = "bgd-codec-execution-options-v1"
RESULT_ROOT_CONTRACT = "bgd-codec-result-artifact-root-v1"
CASE_INDEX_CONTRACT = "bgd-codec-case-result-index-v1"
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_INPUT_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_RESULT_FILE_BYTES = 1024 * 1024 * 1024
MAX_CASES = 5_000
MAX_PIXELS = 150_000_000
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
ZERO_REVISIONS = frozenset({"0" * 40, "0" * 64})
TARGETS = frozenset(registry_validator.TARGETS)
LANE_TO_CAPABILITY = {
    "avif-decode": ("avif", "decode"),
    "avif-encode": ("avif", "encode"),
    "heif-decode": ("heif-hevc", "decode"),
}

_ID = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REVISION = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_ENVIRONMENT_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_TIMESTAMP = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?Z$"
)
_PLACEHOLDER = re.compile(r"\b(?:example|placeholder|tbd|todo|unknown)\b", re.I)

_FILE_BINDING_FIELDS = frozenset({"path", "sha256", "size_bytes"})
_DESCRIPTOR_FIELDS = frozenset(
    {
        "schema_version",
        "descriptor_id",
        "qualification_only",
        "run_mode",
        "candidate",
        "fixtures",
        "producer",
        "execution_options",
        "execution_options_sha256",
    }
)
_CANDIDATE_FIELDS = frozenset(
    {
        "registry",
        "registry_id",
        "candidate_id",
        "candidate_record_sha256",
        "candidate_contract_id",
        "candidate_contract_sha256",
        "format_family",
    }
)
_FIXTURE_FIELDS = frozenset(
    {
        "manifest",
        "manifest_id",
        "artifact_root_path",
        "artifact_root_contract",
        "artifact_root_sha256",
        "lane",
        "fixture_status",
        "required_case_ids",
    }
)
_PRODUCER_FIELDS = frozenset(
    {
        "application_revision",
        "runner",
        "target",
        "profile",
        "source_tree",
        "build_network",
        "toolchain",
        "toolchain_sha256",
        "runtime",
        "runtime_sha256",
    }
)
_TOOLCHAIN_FIELDS = frozenset(
    {
        "contract_id",
        "compiler_id",
        "compiler_version",
        "linker_id",
        "linker_version",
        "rustc_version",
        "cargo_version",
        "build_systems",
        "build_command",
        "environment",
        "native_artifacts",
        "offline",
    }
)
_NAME_VERSION_FIELDS = frozenset({"name", "version"})
_ENVIRONMENT_FIELDS = frozenset({"name", "value"})
_NATIVE_ARTIFACT_FIELDS = frozenset(
    {
        "component_id",
        "source_revision",
        "source_archive_sha256",
        "candidate_required_build_options",
        "candidate_required_build_options_sha256",
        "effective_build_options_contract",
        "effective_build_options",
        "effective_build_options_sha256",
        "candidate_required_build_options_covered",
        "artifact",
    }
)
_RUNTIME_FIELDS = frozenset(
    {
        "contract_id",
        "candidate_contract_sha256",
        "candidate_contract_relation",
        "capabilities",
        "linked_component_ids",
    }
)
_OPTIONS_FIELDS = frozenset(
    {
        "contract_id",
        "network_access",
        "system_codec_access",
        "process_isolation",
        "case_invocations",
    }
)
_INVOCATION_FIELDS = frozenset(
    {
        "case_id",
        "entrypoint",
        "arguments",
        "environment",
        "timeout_milliseconds",
        "address_space_limit_bytes",
        "worker_limit",
        "reference_generator_id",
    }
)
_ATTESTATION_FIELDS = frozenset(
    {
        "schema_version",
        "attestation_id",
        "attestation_sha256",
        "qualification_only",
        "candidate_promotion_claim",
        "run_id",
        "run_descriptor",
        "resolved_identity",
        "started_at_utc",
        "finished_at_utc",
        "duration_milliseconds",
        "case_results_sha256",
        "result_artifacts_root_contract",
        "result_artifacts_root_sha256",
        "run_status",
        "promotion_evidence_eligible",
        "case_results",
    }
)
_DESCRIPTOR_BINDING_FIELDS = frozenset({"sha256", "size_bytes"})
_RESOLVED_FIELDS = frozenset(
    {
        "candidate_id",
        "candidate_record_sha256",
        "candidate_contract_sha256",
        "registry_sha256",
        "fixture_manifest_sha256",
        "fixture_artifact_root_sha256",
        "producer_revision",
        "runner_sha256",
        "target",
        "toolchain_sha256",
        "runtime_sha256",
        "execution_options_sha256",
    }
)
_CASE_RESULT_FIELDS = frozenset(
    {
        "case_id",
        "status",
        "observed_outcome",
        "artifacts",
        "pixel_facts",
        "comparison",
        "rejection",
        "failure",
    }
)
_RESULT_ARTIFACT_FIELDS = frozenset(
    {"artifact_id", "role", "path", "sha256", "size_bytes", "media_type"}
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
_OBSERVED_COMPARISON_FIELDS = frozenset(
    {
        "dimensions_exact",
        "alpha_exact",
        "hidden_rgb_exact",
        "max_rgb_channel_delta",
        "rgb_absolute_error_sum",
    }
)
_REJECTION_FIELDS = frozenset(
    {"error_code", "stage", "full_decode_started", "partial_output_created"}
)
_FAILURE_FIELDS = frozenset({"error_code", "message"})


class CodecRunError(RuntimeError):
    """Raised when a descriptor, attestation, or bound artifact fails closed."""


def _reject_constant(value: str) -> None:
    raise CodecRunError(f"document contains invalid JSON number {value}")


def _reject_float(value: str) -> None:
    raise CodecRunError(f"document must not contain floating-point number {value}")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CodecRunError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _decode_json(data: bytes, label: str) -> Any:
    if len(data) > MAX_JSON_BYTES:
        raise CodecRunError(f"{label} exceeds its byte limit")
    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
            parse_float=_reject_float,
        )
    except UnicodeDecodeError as error:
        raise CodecRunError(f"{label} is not UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise CodecRunError(f"cannot parse {label}: {error}") from error


def _object(value: Any, fields: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CodecRunError(f"{label} must be an object")
    missing = sorted(fields.difference(value))
    extra = sorted(set(value).difference(fields))
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {missing}")
        if extra:
            details.append(f"unexpected {extra}")
        raise CodecRunError(f"{label} has invalid fields: {', '.join(details)}")
    return value


def _text(value: Any, label: str, minimum: int = 1, maximum: int = 4096) -> str:
    if (
        not isinstance(value, str)
        or not minimum <= len(value.strip()) <= maximum
        or any(ord(character) < 32 for character in value)
    ):
        raise CodecRunError(
            f"{label} must contain {minimum}..={maximum} printable characters"
        )
    return value.strip()


def _identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise CodecRunError(f"{label} must be a lowercase ASCII identifier")
    return value


def _not_placeholder(value: Any, label: str, *, maximum: int = 4096) -> str:
    result = _text(value, label, maximum=maximum)
    if _PLACEHOLDER.search(result):
        raise CodecRunError(f"{label} must not contain placeholder text")
    return result


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise CodecRunError(f"{label} must be a lowercase SHA-256")
    return value


def _revision(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _REVISION.fullmatch(value):
        raise CodecRunError(f"{label} must be a 40- or 64-character lowercase revision")
    return value


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or not minimum <= value <= maximum
    ):
        raise CodecRunError(f"{label} must be an integer in {minimum}..={maximum}")
    return value


def _boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise CodecRunError(f"{label} must be boolean")
    return value


def _relative_path(value: Any, label: str) -> str:
    path = _text(value, label, maximum=1024)
    if "\\" in path or "\x00" in path or ":" in path:
        raise CodecRunError(f"{label} contains an unsafe path character")
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise CodecRunError(f"{label} contains an unsafe path component")
    if PurePosixPath(path).is_absolute():
        raise CodecRunError(f"{label} must be relative")
    return path


def _sorted_ids(value: Any, label: str, minimum: int = 1) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= MAX_CASES:
        raise CodecRunError(f"{label} must contain {minimum}..={MAX_CASES} items")
    result = [_identifier(item, f"{label}[{index}]") for index, item in enumerate(value)]
    if result != sorted(set(result)):
        raise CodecRunError(f"{label} must be sorted and unique")
    return result


def _sorted_texts(
    value: Any,
    label: str,
    *,
    minimum: int = 1,
    maximum_items: int = 256,
) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum_items:
        raise CodecRunError(
            f"{label} must contain {minimum}..={maximum_items} items"
        )
    result = [
        _text(item, f"{label}[{index}]", maximum=4096)
        for index, item in enumerate(value)
    ]
    if result != sorted(set(result)):
        raise CodecRunError(f"{label} must be sorted and unique")
    return result


def _ordered_effective_build_options(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= 256:
        raise CodecRunError(f"{label} must contain 1..=256 items")
    result = [
        _text(item, f"{label}[{index}]", maximum=4096)
        for index, item in enumerate(value)
    ]
    if len(result) != len(set(result)):
        raise CodecRunError(f"{label} must contain unique exact options")
    try:
        keys = [
            registry_validator.build_option_semantic_key(option)
            for option in result
        ]
    except ValueError as error:
        raise CodecRunError(f"{label} is invalid: {error}") from error
    if len(keys) != len(set(keys)):
        raise CodecRunError(
            f"{label} contains duplicate effective option keys after semantic "
            "normalization; the final value would be order-dependent"
        )
    return result


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _canonical_digest(contract: str, value: Any) -> str:
    return hashlib.sha256(
        _canonical_bytes({"contract": contract, "value": value})
    ).hexdigest()


def fixture_artifact_root_sha256(manifest: dict[str, Any]) -> str:
    bindings: dict[str, tuple[str, int]] = {}

    def add(binding: dict[str, Any]) -> None:
        identity = (binding["sha256"], binding["size_bytes"])
        previous = bindings.setdefault(binding["path"], identity)
        if previous != identity:
            raise CodecRunError(
                f"fixture path {binding['path']!r} has conflicting identities"
            )

    for license_record in manifest["licenses"]:
        add(license_record["evidence"])
    for generator in manifest["generators"]:
        add(generator["executable"])
        add(generator["recipe"])
    for artifact in manifest["artifacts"]:
        add(artifact)
    files = [
        {"path": path, "sha256": digest, "size_bytes": size}
        for path, (digest, size) in sorted(bindings.items())
    ]
    return _canonical_digest(FIXTURE_ROOT_CONTRACT, files)


def case_results_sha256(case_results: list[dict[str, Any]]) -> str:
    return _canonical_digest(CASE_INDEX_CONTRACT, case_results)


def result_artifact_root_sha256(case_results: list[dict[str, Any]]) -> str:
    entries = []
    for case_result in case_results:
        for artifact in case_result["artifacts"]:
            entries.append(
                {
                    "case_id": case_result["case_id"],
                    "artifact_id": artifact["artifact_id"],
                    "role": artifact["role"],
                    "path": artifact["path"],
                    "sha256": artifact["sha256"],
                    "size_bytes": artifact["size_bytes"],
                    "media_type": artifact["media_type"],
                }
            )
    entries.sort(key=lambda item: (item["case_id"], item["artifact_id"]))
    return _canonical_digest(RESULT_ROOT_CONTRACT, entries)


def attestation_sha256(attestation: dict[str, Any]) -> str:
    payload = dict(attestation)
    payload.pop("attestation_sha256", None)
    return _canonical_digest(ATTESTATION_ID, payload)


def _regular_json_file(path: Path, label: str) -> bytes:
    try:
        return read_verified_bytes(path, label, maximum=MAX_JSON_BYTES)
    except VerifiedFileError as error:
        raise CodecRunError(str(error)) from error


def _contained_regular_file(
    root: Path,
    relative: str,
    label: str,
    *,
    maximum: int,
) -> Path:
    candidate = root.joinpath(*PurePosixPath(relative).parts)
    current = root
    for part in PurePosixPath(relative).parts:
        current /= part
        if current.is_symlink():
            raise CodecRunError(f"{label} must not use symlinks")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
        metadata = candidate.lstat()
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        raise CodecRunError(f"cannot resolve {label}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise CodecRunError(f"{label} must be a regular file")
    if not 1 <= metadata.st_size <= maximum:
        raise CodecRunError(f"{label} has an invalid byte size")
    return candidate


def _resolve_root(
    root: Path,
    label: str,
    *,
    repository_disjoint: bool = False,
) -> Path:
    if root.is_symlink():
        raise CodecRunError(f"{label} must not be a symlink")
    try:
        resolved = root.resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError) as error:
        raise CodecRunError(f"cannot resolve {label}: {error}") from error
    if not resolved.is_dir():
        raise CodecRunError(f"{label} must be a directory")
    if repository_disjoint:
        repository = REPOSITORY_ROOT.resolve(strict=True)
        if _is_contained(resolved, repository) or _is_contained(repository, resolved):
            raise CodecRunError(f"{label} must be disjoint from the repository")
    return resolved


def _is_contained(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _binding(
    value: Any,
    label: str,
    root: Path,
    paths: dict[str, tuple[str, int]],
    *,
    maximum: int = MAX_INPUT_FILE_BYTES,
) -> tuple[dict[str, Any], Path]:
    binding = _object(value, _FILE_BINDING_FIELDS, label)
    relative = _relative_path(binding["path"], f"{label}.path")
    digest = _digest(binding["sha256"], f"{label}.sha256")
    size = _integer(binding["size_bytes"], f"{label}.size_bytes", 1, maximum)
    identity = (digest, size)
    previous = paths.setdefault(relative, identity)
    if previous != identity:
        raise CodecRunError(f"path {relative!r} has conflicting identities")
    path = _contained_regular_file(root, relative, label, maximum=maximum)
    try:
        with open_verified_reader(
            path,
            label,
            maximum=maximum,
            minimum=1,
            expected_size=size,
            expected_sha256=digest,
        ):
            pass
    except VerifiedFileError as error:
        raise CodecRunError(str(error)) from error
    return binding, path


def _bound_json_bytes(
    value: Any,
    label: str,
    root: Path,
    paths: dict[str, tuple[str, int]],
) -> tuple[dict[str, Any], Path, bytes]:
    """Verify a JSON binding and return bytes read from a verified no-follow handle."""

    binding, path = _binding(
        value,
        label,
        root,
        paths,
        maximum=MAX_JSON_BYTES,
    )
    try:
        data = read_verified_bytes(
            path,
            label,
            maximum=MAX_JSON_BYTES,
            minimum=1,
            expected_size=binding["size_bytes"],
            expected_sha256=binding["sha256"],
        )
    except VerifiedFileError as error:
        raise CodecRunError(str(error)) from error
    return binding, path, data


def _candidate_can_accept_fixture_case(
    candidate: dict[str, Any], case: dict[str, Any]
) -> tuple[bool, str | None]:
    if case["disposition"] != "accepted" or case["gate"] not in {
        "avif-decode",
        "heif-decode",
    }:
        return True, None
    semantics = set(case["semantic_classes"])
    decode = candidate["decode_contract"]
    if (
        {"clap-before-orientation", "irot-imir-clap"}.intersection(semantics)
        and decode["transforms"]["clap"] != "apply-once-before-orientation"
    ):
        return False, sorted(
            {"clap-before-orientation", "irot-imir-clap"}.intersection(semantics)
        )[0]
    if (
        "icc-cicp-precedence" in semantics
        and decode["color"]["icc_cicp_precedence"]
        not in {"icc-first", "cicp-first"}
    ):
        return False, "icc-cicp-precedence"
    if (
        {
            "still-rgba8-premultiplied",
            "still-hevc-rgba8-premultiplied",
        }.intersection(semantics)
        and decode["alpha"]["premultiplied_input"] != "unpremultiply-to-straight"
    ):
        return False, sorted(
            {
                "still-rgba8-premultiplied",
                "still-hevc-rgba8-premultiplied",
            }.intersection(semantics)
        )[0]
    return True, None


def _validate_toolchain(
    value: Any,
    label: str,
    root: Path,
    paths: dict[str, tuple[str, int]],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    toolchain = _object(value, _TOOLCHAIN_FIELDS, label)
    if toolchain["contract_id"] != TOOLCHAIN_CONTRACT_ID:
        raise CodecRunError(f"{label}.contract_id is unsupported")
    for key in (
        "compiler_id",
        "compiler_version",
        "linker_id",
        "linker_version",
        "rustc_version",
        "cargo_version",
    ):
        _not_placeholder(toolchain[key], f"{label}.{key}", maximum=512)
    systems = toolchain["build_systems"]
    if not isinstance(systems, list) or not 1 <= len(systems) <= 16:
        raise CodecRunError(f"{label}.build_systems must be a bounded nonempty array")
    system_names = []
    for index, raw_system in enumerate(systems):
        system = _object(
            raw_system, _NAME_VERSION_FIELDS, f"{label}.build_systems[{index}]"
        )
        name = _identifier(system["name"], f"{label}.build_systems[{index}].name")
        _not_placeholder(
            system["version"], f"{label}.build_systems[{index}].version", maximum=128
        )
        system_names.append(name)
    if system_names != sorted(set(system_names)):
        raise CodecRunError(f"{label}.build_systems must be sorted by unique name")
    command = toolchain["build_command"]
    if not isinstance(command, list) or not 1 <= len(command) <= 256:
        raise CodecRunError(f"{label}.build_command must be a bounded nonempty array")
    for index, argument in enumerate(command):
        _not_placeholder(argument, f"{label}.build_command[{index}]", maximum=4096)
    environments = toolchain["environment"]
    if not isinstance(environments, list) or len(environments) > 128:
        raise CodecRunError(f"{label}.environment must be a bounded array")
    names = []
    for index, raw_environment in enumerate(environments):
        environment = _object(
            raw_environment, _ENVIRONMENT_FIELDS, f"{label}.environment[{index}]"
        )
        name = environment["name"]
        if not isinstance(name, str) or not _ENVIRONMENT_NAME.fullmatch(name):
            raise CodecRunError(
                f"{label}.environment[{index}].name must be an uppercase variable name"
            )
        _text(environment["value"], f"{label}.environment[{index}].value", maximum=4096)
        names.append(name)
    if names != sorted(set(names)):
        raise CodecRunError(f"{label}.environment must be sorted by unique name")
    native = toolchain["native_artifacts"]
    if not isinstance(native, list) or not 1 <= len(native) <= 64:
        raise CodecRunError(f"{label}.native_artifacts must be a bounded nonempty array")
    native_records: dict[str, dict[str, Any]] = {}
    for index, raw_artifact in enumerate(native):
        native_artifact = _object(
            raw_artifact,
            _NATIVE_ARTIFACT_FIELDS,
            f"{label}.native_artifacts[{index}]",
        )
        component_id = _identifier(
            native_artifact["component_id"],
            f"{label}.native_artifacts[{index}].component_id",
        )
        _revision(
            native_artifact["source_revision"],
            f"{label}.native_artifacts[{index}].source_revision",
        )
        _digest(
            native_artifact["source_archive_sha256"],
            f"{label}.native_artifacts[{index}].source_archive_sha256",
        )
        required_options = _sorted_texts(
            native_artifact["candidate_required_build_options"],
            f"{label}.native_artifacts[{index}].candidate_required_build_options",
        )
        expected_required_hash = _canonical_digest(
            COMPONENT_REQUIRED_BUILD_OPTIONS_CONTRACT, required_options
        )
        if (
            native_artifact["candidate_required_build_options_sha256"]
            != expected_required_hash
        ):
            raise CodecRunError(
                f"{label}.native_artifacts[{index}] candidate-required-options "
                "hash mismatch"
            )
        if (
            native_artifact["effective_build_options_contract"]
            != COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT
        ):
            raise CodecRunError(
                f"{label}.native_artifacts[{index}] effective-build-options "
                "contract is unsupported"
            )
        effective_options = _ordered_effective_build_options(
            native_artifact["effective_build_options"],
            f"{label}.native_artifacts[{index}].effective_build_options",
        )
        expected_effective_hash = _canonical_digest(
            COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT, effective_options
        )
        if native_artifact["effective_build_options_sha256"] != expected_effective_hash:
            raise CodecRunError(
                f"{label}.native_artifacts[{index}] effective-build-options "
                "hash mismatch"
            )
        required_covered = set(required_options).issubset(effective_options)
        if not isinstance(
            native_artifact["candidate_required_build_options_covered"], bool
        ):
            raise CodecRunError(
                f"{label}.native_artifacts[{index}]."
                "candidate_required_build_options_covered must be boolean"
            )
        if (
            native_artifact["candidate_required_build_options_covered"]
            is not required_covered
        ):
            raise CodecRunError(
                f"{label}.native_artifacts[{index}] candidate-required-options "
                "coverage claim disagrees with the complete effective option list"
            )
        _binding(
            native_artifact["artifact"],
            f"{label}.native_artifacts[{index}].artifact",
            root,
            paths,
        )
        if component_id in native_records:
            raise CodecRunError(f"{label}.native_artifacts has a duplicate component_id")
        native_records[component_id] = native_artifact
    if list(native_records) != sorted(native_records):
        raise CodecRunError(f"{label}.native_artifacts must be sorted by component_id")
    _boolean(toolchain["offline"], f"{label}.offline")
    return toolchain, native_records


def _validate_runtime(
    value: Any,
    label: str,
    candidate: dict[str, Any],
    native_records: dict[str, dict[str, Any]],
    candidate_contract_hash: str,
) -> tuple[dict[str, Any], bool]:
    runtime = _object(value, _RUNTIME_FIELDS, label)
    if runtime["contract_id"] != RUNTIME_CONTRACT_ID:
        raise CodecRunError(f"{label}.contract_id is unsupported")
    if runtime["candidate_contract_sha256"] != candidate_contract_hash:
        raise CodecRunError(f"{label}.candidate_contract_sha256 is stale")
    relation = runtime["candidate_contract_relation"]
    if relation not in {"exact", "diagnostic-subset"}:
        raise CodecRunError(f"{label}.candidate_contract_relation is unsupported")
    capabilities = _sorted_ids(runtime["capabilities"], f"{label}.capabilities")
    if not set(capabilities).issubset({"decode", "encode"}):
        raise CodecRunError(f"{label}.capabilities contains an unsupported capability")
    candidate_capabilities = candidate["capabilities"]
    if not set(capabilities).issubset(candidate_capabilities):
        raise CodecRunError(f"{label}.capabilities exceeds the candidate contract")
    linked = _sorted_ids(
        runtime["linked_component_ids"], f"{label}.linked_component_ids"
    )
    if set(linked) != set(native_records):
        raise CodecRunError(
            f"{label}.linked_component_ids must match the bound native artifacts"
        )
    candidate_components = {
        component["component_id"]: component
        for component in candidate["source_components"]
    }
    if not set(linked).issubset(candidate_components):
        raise CodecRunError(f"{label} links a component outside the candidate contract")
    component_inputs_match = True
    for component_id, native_record in native_records.items():
        component = candidate_components[component_id]
        candidate_required_options = component["required_build_options"]
        expected_required_hash = _canonical_digest(
            COMPONENT_REQUIRED_BUILD_OPTIONS_CONTRACT,
            candidate_required_options,
        )
        if (
            native_record["candidate_required_build_options"]
            != candidate_required_options
            or native_record["candidate_required_build_options_sha256"]
            != expected_required_hash
        ):
            raise CodecRunError(
                f"{label} native artifact {component_id!r} does not bind the "
                "candidate's exact ordered required build options"
            )
        if (
            native_record["source_revision"] != component["immutable_revision"]
            or native_record["source_archive_sha256"]
            != component["source_archive"]["sha256"]
            or native_record["candidate_required_build_options_covered"] is not True
        ):
            component_inputs_match = False
    exact = (
        capabilities == candidate_capabilities
        and linked == sorted(candidate_components)
        and component_inputs_match
    )
    expected_relation = "exact" if exact else "diagnostic-subset"
    if relation != expected_relation:
        raise CodecRunError(
            f"{label}.candidate_contract_relation must be {expected_relation!r} "
            "for the bound source, candidate-required-option coverage, capability, "
            "and linkage identities; target-specific effective options are bound "
            "separately and validated by the interlocked source-build evidence bridge"
        )
    return runtime, exact


def _validate_invocations(
    value: Any,
    label: str,
    required_case_ids: list[str],
    lane: str,
    cases: dict[str, dict[str, Any]],
    minimum_address_space: int,
) -> dict[str, Any]:
    options = _object(value, _OPTIONS_FIELDS, label)
    if options["contract_id"] != OPTIONS_CONTRACT_ID:
        raise CodecRunError(f"{label}.contract_id is unsupported")
    if options["network_access"] != "forbidden":
        raise CodecRunError(f"{label}.network_access must be forbidden")
    if options["system_codec_access"] != "forbidden":
        raise CodecRunError(f"{label}.system_codec_access must be forbidden")
    if options["process_isolation"] != "fresh-process-per-case":
        raise CodecRunError(f"{label}.process_isolation is unsupported")
    invocations = options["case_invocations"]
    if not isinstance(invocations, list) or len(invocations) != len(required_case_ids):
        raise CodecRunError(f"{label}.case_invocations must cover every required case once")
    observed_ids = []
    entrypoint = "candidate-encode" if lane == "avif-encode" else "candidate-decode"
    for index, raw_invocation in enumerate(invocations):
        invocation_label = f"{label}.case_invocations[{index}]"
        invocation = _object(raw_invocation, _INVOCATION_FIELDS, invocation_label)
        case_id = _identifier(invocation["case_id"], f"{invocation_label}.case_id")
        if case_id not in cases:
            raise CodecRunError(f"{invocation_label} references an unknown fixture case")
        if invocation["entrypoint"] != entrypoint:
            raise CodecRunError(f"{invocation_label}.entrypoint disagrees with the lane")
        arguments = invocation["arguments"]
        if not isinstance(arguments, list) or len(arguments) > 128:
            raise CodecRunError(f"{invocation_label}.arguments must be a bounded array")
        for argument_index, argument in enumerate(arguments):
            _text(
                argument,
                f"{invocation_label}.arguments[{argument_index}]",
                maximum=4096,
            )
        environment = invocation["environment"]
        if not isinstance(environment, list) or environment:
            raise CodecRunError(
                f"{invocation_label}.environment must be empty; bind build inputs in the toolchain"
            )
        _integer(
            invocation["timeout_milliseconds"],
            f"{invocation_label}.timeout_milliseconds",
            1,
            3_600_000,
        )
        address_space = _integer(
            invocation["address_space_limit_bytes"],
            f"{invocation_label}.address_space_limit_bytes",
            1,
            34_359_738_368,
        )
        if address_space < minimum_address_space:
            raise CodecRunError(
                f"{invocation_label}.address_space_limit_bytes is below the candidate working-set contract"
            )
        expected_workers = 1
        _integer(invocation["worker_limit"], f"{invocation_label}.worker_limit", 1, 64)
        if invocation["worker_limit"] != expected_workers:
            raise CodecRunError(f"{invocation_label}.worker_limit must be 1 for v1")
        reference = invocation["reference_generator_id"]
        expected_reference = cases[case_id]["expected"]["reference_generator_id"]
        if cases[case_id]["disposition"] == "accepted":
            if reference != expected_reference:
                raise CodecRunError(
                    f"{invocation_label}.reference_generator_id must bind the fixture reference"
                )
        elif reference is not None:
            raise CodecRunError(
                f"{invocation_label}.reference_generator_id must be null for a rejection case"
            )
        observed_ids.append(case_id)
    if observed_ids != required_case_ids:
        raise CodecRunError(f"{label}.case_invocations must be sorted by required case ID")
    return options


class DescriptorContext:
    """Resolved identities used to validate an attestation."""

    def __init__(
        self,
        *,
        descriptor: dict[str, Any],
        descriptor_bytes: bytes,
        candidate: dict[str, Any],
        fixture_manifest: dict[str, Any],
        input_root: Path,
        fixture_root: Path,
        cases: dict[str, dict[str, Any]],
        promotion_capable: bool,
    ) -> None:
        self.descriptor = descriptor
        self.descriptor_bytes = descriptor_bytes
        self.descriptor_sha256 = hashlib.sha256(descriptor_bytes).hexdigest()
        self.candidate = candidate
        self.fixture_manifest = fixture_manifest
        self.input_root = input_root
        self.fixture_root = fixture_root
        self.cases = cases
        self.promotion_capable = promotion_capable


def decode_descriptor(data: bytes, *, input_root: Path) -> DescriptorContext:
    descriptor = _object(_decode_json(data, "run descriptor"), _DESCRIPTOR_FIELDS, "descriptor")
    if descriptor["schema_version"] != 1 or descriptor["descriptor_id"] != DESCRIPTOR_ID:
        raise CodecRunError("run descriptor identity/version is unsupported")
    if descriptor["qualification_only"] is not True:
        raise CodecRunError("run descriptor must remain qualification-only")
    run_mode = descriptor["run_mode"]
    if run_mode != "diagnostic":
        raise CodecRunError(
            "qualification run v1 is diagnostic-only while the candidate-registry "
            "promotion interlock is closed, fixture execution remains runner-pending, "
            "and required evidence payload bridges are incomplete"
        )

    root = _resolve_root(input_root, "input root", repository_disjoint=True)
    paths: dict[str, tuple[str, int]] = {}
    candidate_identity = _object(descriptor["candidate"], _CANDIDATE_FIELDS, "candidate")
    registry_binding, _registry_path, registry_bytes = _bound_json_bytes(
        candidate_identity["registry"], "candidate.registry", root, paths
    )
    try:
        registry = registry_validator.decode_registry(registry_bytes, evidence_root=root)
    except registry_validator.CodecRegistryError as error:
        raise CodecRunError(f"bound candidate registry is invalid: {error}") from error
    if candidate_identity["registry_id"] != registry["registry_id"]:
        raise CodecRunError("candidate.registry_id disagrees with the bound registry")
    candidate_id = _identifier(candidate_identity["candidate_id"], "candidate.candidate_id")
    matches = [item for item in registry["candidates"] if item["candidate_id"] == candidate_id]
    if len(matches) != 1:
        raise CodecRunError("candidate_id does not resolve uniquely in the bound registry")
    candidate = matches[0]
    if candidate_identity["candidate_record_sha256"] != candidate["record_sha256"]:
        raise CodecRunError("candidate record hash disagrees with the bound registry")
    if candidate_identity["candidate_contract_id"] != CANDIDATE_CONTRACT_ID:
        raise CodecRunError("candidate execution-contract identity is unsupported")
    contract_hash = candidate_contract_sha256(candidate)
    if candidate_identity["candidate_contract_sha256"] != contract_hash:
        raise CodecRunError("candidate execution-contract hash mismatch")
    if candidate_identity["format_family"] != candidate["format_family"]:
        raise CodecRunError("candidate format family disagrees with the bound registry")

    fixture_identity = _object(descriptor["fixtures"], _FIXTURE_FIELDS, "fixtures")
    manifest_binding, _manifest_path, manifest_bytes = _bound_json_bytes(
        fixture_identity["manifest"], "fixtures.manifest", root, paths
    )
    artifact_root_relative = _relative_path(
        fixture_identity["artifact_root_path"], "fixtures.artifact_root_path"
    )
    fixture_root = _resolve_root(
        root.joinpath(*PurePosixPath(artifact_root_relative).parts),
        "fixture artifact root",
    )
    try:
        fixture_manifest = fixture_validator.decode_manifest(
            manifest_bytes, artifact_root=fixture_root
        )
    except fixture_validator.FixtureManifestError as error:
        raise CodecRunError(f"bound fixture manifest is invalid: {error}") from error
    if fixture_identity["manifest_id"] != fixture_manifest["manifest_id"]:
        raise CodecRunError("fixtures.manifest_id disagrees with the bound manifest")
    if fixture_identity["artifact_root_contract"] != FIXTURE_ROOT_CONTRACT:
        raise CodecRunError("fixtures.artifact_root_contract is unsupported")
    fixture_root_hash = fixture_artifact_root_sha256(fixture_manifest)
    if fixture_identity["artifact_root_sha256"] != fixture_root_hash:
        raise CodecRunError("fixture artifact-root hash mismatch")
    lane = fixture_identity["lane"]
    if lane not in LANE_TO_CAPABILITY:
        raise CodecRunError("fixtures.lane is unsupported")
    required_family, required_capability = LANE_TO_CAPABILITY[lane]
    if candidate["format_family"] != required_family or required_capability not in candidate["capabilities"]:
        raise CodecRunError("candidate capabilities do not support the requested fixture lane")
    status_key = fixture_validator.CASE_TO_GATE[lane]
    fixture_status = fixture_manifest["fixture_status"][status_key]
    if fixture_identity["fixture_status"] != fixture_status:
        raise CodecRunError("fixtures.fixture_status disagrees with the bound manifest")
    lane_cases = {
        case["case_id"]: case for case in fixture_manifest["cases"] if case["gate"] == lane
    }
    required_case_ids = _sorted_ids(
        fixture_identity["required_case_ids"], "fixtures.required_case_ids"
    )
    if not set(required_case_ids).issubset(lane_cases):
        raise CodecRunError("fixtures.required_case_ids names a case outside the selected lane")
    producer = _object(descriptor["producer"], _PRODUCER_FIELDS, "producer")
    revision = _revision(producer["application_revision"], "producer.application_revision")
    runner_binding, _ = _binding(producer["runner"], "producer.runner", root, paths)
    if producer["target"] not in TARGETS:
        raise CodecRunError("producer.target is outside the release matrix")
    if producer["profile"] not in {"debug", "release"}:
        raise CodecRunError("producer.profile is unsupported")
    if producer["source_tree"] not in {"clean", "dirty", "unknown"}:
        raise CodecRunError("producer.source_tree is unsupported")
    if producer["build_network"] not in {"offline", "observed", "unknown"}:
        raise CodecRunError("producer.build_network is unsupported")
    toolchain, native_records = _validate_toolchain(
        producer["toolchain"], "producer.toolchain", root, paths
    )
    toolchain_hash = _canonical_digest(TOOLCHAIN_CONTRACT_ID, toolchain)
    if producer["toolchain_sha256"] != toolchain_hash:
        raise CodecRunError("producer toolchain hash mismatch")
    runtime, runtime_exact = _validate_runtime(
        producer["runtime"],
        "producer.runtime",
        candidate,
        native_records,
        contract_hash,
    )
    runtime_hash = _canonical_digest(RUNTIME_CONTRACT_ID, runtime)
    if producer["runtime_sha256"] != runtime_hash:
        raise CodecRunError("producer runtime-binding hash mismatch")

    minimum_address_space = candidate["decode_contract"]["limits"][
        "max_rust_rgba_working_set_bytes"
    ]
    options = _validate_invocations(
        descriptor["execution_options"],
        "execution_options",
        required_case_ids,
        lane,
        lane_cases,
        minimum_address_space,
    )
    options_hash = _canonical_digest(OPTIONS_CONTRACT_ID, options)
    if descriptor["execution_options_sha256"] != options_hash:
        raise CodecRunError("execution-options hash mismatch")

    promotion_capable = False
    return DescriptorContext(
        descriptor=descriptor,
        descriptor_bytes=data,
        candidate=candidate,
        fixture_manifest=fixture_manifest,
        input_root=root,
        fixture_root=fixture_root,
        cases={case_id: lane_cases[case_id] for case_id in required_case_ids},
        promotion_capable=promotion_capable,
    )


def load_descriptor(path: Path, *, input_root: Path) -> DescriptorContext:
    return decode_descriptor(_regular_json_file(path, "run descriptor"), input_root=input_root)


def _validate_timestamp(value: Any, label: str) -> datetime:
    text = _text(value, label, maximum=40)
    if not _TIMESTAMP.fullmatch(text):
        raise CodecRunError(f"{label} must be an RFC 3339 UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(text[:-1] + "+00:00")
    except ValueError as error:
        raise CodecRunError(f"{label} is not a real timestamp") from error
    if parsed.tzinfo != timezone.utc:
        raise CodecRunError(f"{label} must use UTC")
    return parsed


def _validate_declared_pixel_facts(value: Any, label: str) -> dict[str, Any]:
    facts = _object(value, _PIXEL_FIELDS, label)
    if facts["pixel_contract"] != "oriented-straight-rgba8-v1":
        raise CodecRunError(f"{label}.pixel_contract is unsupported")
    width = _integer(facts["width"], f"{label}.width", 1, 65_535)
    height = _integer(facts["height"], f"{label}.height", 1, 65_535)
    pixels = width * height
    if pixels > MAX_PIXELS:
        raise CodecRunError(f"{label} exceeds the pixel limit")
    _digest(facts["rgba_sha256"], f"{label}.rgba_sha256")
    _digest(facts["alpha_sha256"], f"{label}.alpha_sha256")
    alpha_min = _integer(facts["alpha_min"], f"{label}.alpha_min", 0, 255)
    alpha_max = _integer(facts["alpha_max"], f"{label}.alpha_max", 0, 255)
    if alpha_min > alpha_max:
        raise CodecRunError(f"{label}.alpha_min exceeds alpha_max")
    _integer(facts["alpha_level_count"], f"{label}.alpha_level_count", 1, 256)
    counts = [
        _integer(facts[key], f"{label}.{key}", 0, pixels)
        for key in (
            "transparent_pixel_count",
            "partial_alpha_pixel_count",
            "opaque_pixel_count",
        )
    ]
    if sum(counts) != pixels:
        raise CodecRunError(f"{label} alpha population does not sum to dimensions")
    hidden_count = _integer(
        facts["hidden_rgb_nonzero_transparent_pixel_count"],
        f"{label}.hidden_rgb_nonzero_transparent_pixel_count",
        0,
        counts[0],
    )
    if counts[0]:
        _digest(facts["hidden_rgb_sha256"], f"{label}.hidden_rgb_sha256")
    elif facts["hidden_rgb_sha256"] is not None or hidden_count:
        raise CodecRunError(f"{label} has hidden-RGB facts without transparent pixels")
    _identifier(facts["orientation_contract"], f"{label}.orientation_contract")
    if facts["color_contract"] != "srgb8-v1":
        raise CodecRunError(f"{label}.color_contract is unsupported")
    if facts["alpha_contract"] != "straight-unassociated-dirty-v1":
        raise CodecRunError(f"{label}.alpha_contract is unsupported")
    return facts


def _validate_observed_comparison(value: Any, label: str, pixels: int) -> dict[str, Any]:
    comparison = _object(value, _OBSERVED_COMPARISON_FIELDS, label)
    for key in ("dimensions_exact", "alpha_exact", "hidden_rgb_exact"):
        _boolean(comparison[key], f"{label}.{key}")
    _integer(
        comparison["max_rgb_channel_delta"],
        f"{label}.max_rgb_channel_delta",
        0,
        255,
    )
    _integer(
        comparison["rgb_absolute_error_sum"],
        f"{label}.rgb_absolute_error_sum",
        0,
        pixels * 3 * 255,
    )
    return comparison


def _validate_rejection(value: Any, label: str) -> dict[str, Any]:
    rejection = _object(value, _REJECTION_FIELDS, label)
    _identifier(rejection["error_code"], f"{label}.error_code")
    if rejection["stage"] not in {
        "container-probe",
        "decode",
        "encode-options",
        "encode",
    }:
        raise CodecRunError(f"{label}.stage is unsupported")
    _boolean(rejection["full_decode_started"], f"{label}.full_decode_started")
    _boolean(rejection["partial_output_created"], f"{label}.partial_output_created")
    return rejection


def _validate_failure(value: Any, label: str) -> dict[str, Any]:
    failure = _object(value, _FAILURE_FIELDS, label)
    _identifier(failure["error_code"], f"{label}.error_code")
    _text(failure["message"], f"{label}.message", minimum=12, maximum=4096)
    return failure


def _verify_raw_pixel_facts(
    rgba_path: Path,
    alpha_path: Path,
    rgba_artifact: dict[str, Any],
    alpha_artifact: dict[str, Any],
    facts: dict[str, Any],
    label: str,
) -> None:
    expected_pixels = facts["width"] * facts["height"]
    if rgba_artifact["size_bytes"] != expected_pixels * 4:
        raise CodecRunError(f"{label} RGBA artifact size disagrees with dimensions")
    if alpha_artifact["size_bytes"] != expected_pixels:
        raise CodecRunError(f"{label} alpha artifact size disagrees with dimensions")
    if facts["rgba_sha256"] != rgba_artifact["sha256"]:
        raise CodecRunError(f"{label} RGBA fact hash disagrees with its artifact")
    if facts["alpha_sha256"] != alpha_artifact["sha256"]:
        raise CodecRunError(f"{label} alpha fact hash disagrees with its artifact")
    transparent = partial = opaque = hidden_nonzero = observed_pixels = 0
    alpha_levels: set[int] = set()
    alpha_hasher = hashlib.sha256()
    hidden_hasher = hashlib.sha256()
    try:
        with open_verified_reader(
            rgba_path,
            f"{label} RGBA artifact",
            maximum=MAX_RESULT_FILE_BYTES,
            minimum=1,
            expected_size=rgba_artifact["size_bytes"],
            expected_sha256=rgba_artifact["sha256"],
        ) as rgba_file, open_verified_reader(
            alpha_path,
            f"{label} alpha artifact",
            maximum=MAX_RESULT_FILE_BYTES,
            minimum=1,
            expected_size=alpha_artifact["size_bytes"],
            expected_sha256=alpha_artifact["sha256"],
        ) as alpha_file:
            while rgba_chunk := rgba_file.read(1024 * 1024):
                if len(rgba_chunk) % 4:
                    raise CodecRunError(f"{label} RGBA artifact is truncated")
                alpha_chunk = rgba_chunk[3::4]
                if alpha_file.read(len(alpha_chunk)) != alpha_chunk:
                    raise CodecRunError(f"{label} RGBA and alpha artifacts disagree")
                alpha_hasher.update(alpha_chunk)
                observed_pixels += len(alpha_chunk)
                for index, alpha_value in enumerate(alpha_chunk):
                    alpha_levels.add(alpha_value)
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
            if alpha_file.read(1):
                raise CodecRunError(f"{label} alpha artifact has trailing bytes")
    except VerifiedFileError as error:
        raise CodecRunError(str(error)) from error
    if observed_pixels != expected_pixels:
        raise CodecRunError(f"{label} raw pixel count disagrees with dimensions")
    observed = {
        "alpha_sha256": alpha_hasher.hexdigest(),
        "alpha_min": min(alpha_levels),
        "alpha_max": max(alpha_levels),
        "alpha_level_count": len(alpha_levels),
        "transparent_pixel_count": transparent,
        "partial_alpha_pixel_count": partial,
        "opaque_pixel_count": opaque,
        "hidden_rgb_nonzero_transparent_pixel_count": hidden_nonzero,
        "hidden_rgb_sha256": hidden_hasher.hexdigest() if transparent else None,
    }
    for key, actual in observed.items():
        if facts[key] != actual:
            raise CodecRunError(f"{label} declared {key} does not match raw bytes")


def _compare_rgba(
    observed_path: Path,
    observed_artifact: dict[str, Any],
    reference_path: Path,
    reference_artifact: dict[str, Any],
    label: str,
) -> dict[str, Any]:
    maximum_delta = 0
    absolute_error_sum = 0
    alpha_exact = True
    hidden_exact = True
    observed_bytes = reference_bytes = 0
    try:
        with open_verified_reader(
            observed_path,
            f"{label} observed RGBA artifact",
            maximum=MAX_RESULT_FILE_BYTES,
            minimum=1,
            expected_size=observed_artifact["size_bytes"],
            expected_sha256=observed_artifact["sha256"],
        ) as observed_file, open_verified_reader(
            reference_path,
            f"{label} reference RGBA artifact",
            maximum=MAX_INPUT_FILE_BYTES,
            minimum=1,
            expected_size=reference_artifact["size_bytes"],
            expected_sha256=reference_artifact["sha256"],
        ) as reference_file:
            while observed_chunk := observed_file.read(1024 * 1024):
                if len(observed_chunk) % 4:
                    raise CodecRunError(f"{label} observed RGBA is truncated")
                reference_chunk = reference_file.read(len(observed_chunk))
                observed_bytes += len(observed_chunk)
                reference_bytes += len(reference_chunk)
                if len(reference_chunk) != len(observed_chunk):
                    break
                for index in range(0, len(observed_chunk), 4):
                    observed_alpha = observed_chunk[index + 3]
                    reference_alpha = reference_chunk[index + 3]
                    if observed_alpha != reference_alpha:
                        alpha_exact = False
                    if (
                        reference_alpha == 0
                        and observed_chunk[index : index + 3]
                        != reference_chunk[index : index + 3]
                    ):
                        hidden_exact = False
                    for channel in range(3):
                        delta = abs(
                            observed_chunk[index + channel]
                            - reference_chunk[index + channel]
                        )
                        maximum_delta = max(maximum_delta, delta)
                        absolute_error_sum += delta
            trailing = reference_file.read(1024 * 1024)
            reference_bytes += len(trailing)
            while trailing:
                trailing = reference_file.read(1024 * 1024)
                reference_bytes += len(trailing)
    except VerifiedFileError as error:
        raise CodecRunError(str(error)) from error
    return {
        "dimensions_exact": observed_bytes == reference_bytes,
        "alpha_exact": alpha_exact and observed_bytes == reference_bytes,
        "hidden_rgb_exact": hidden_exact and observed_bytes == reference_bytes,
        "max_rgb_channel_delta": maximum_delta,
        "rgb_absolute_error_sum": absolute_error_sum,
    }


def _fixture_artifact(
    context: DescriptorContext, artifact_id: str
) -> tuple[dict[str, Any], Path]:
    artifacts = {
        artifact["artifact_id"]: artifact for artifact in context.fixture_manifest["artifacts"]
    }
    artifact = artifacts[artifact_id]
    return artifact, context.fixture_root.joinpath(
        *PurePosixPath(artifact["path"]).parts
    )


def _validate_result_artifact(
    value: Any,
    label: str,
    root: Path,
    paths: dict[str, tuple[str, int]],
) -> tuple[dict[str, Any], Path]:
    artifact = _object(value, _RESULT_ARTIFACT_FIELDS, label)
    _identifier(artifact["artifact_id"], f"{label}.artifact_id")
    if artifact["role"] not in {
        "candidate-container",
        "observed-rgba",
        "observed-alpha",
        "diagnostic-log",
    }:
        raise CodecRunError(f"{label}.role is unsupported")
    allowed_media = {
        "image/avif",
        "application/x-bgd-rgba8",
        "application/x-bgd-alpha8",
        "text/plain",
        "application/json",
    }
    if artifact["media_type"] not in allowed_media:
        raise CodecRunError(f"{label}.media_type is unsupported")
    expected_media = {
        "candidate-container": "image/avif",
        "observed-rgba": "application/x-bgd-rgba8",
        "observed-alpha": "application/x-bgd-alpha8",
    }
    if artifact["role"] in expected_media and artifact["media_type"] != expected_media[artifact["role"]]:
        raise CodecRunError(f"{label} role/media type mismatch")
    relative_path = _relative_path(artifact["path"], f"{label}.path")
    if relative_path in paths:
        raise CodecRunError(f"result artifact path {relative_path!r} is reused")
    binding, path = _binding(
        {key: artifact[key] for key in _FILE_BINDING_FIELDS},
        label,
        root,
        paths,
        maximum=MAX_RESULT_FILE_BYTES,
    )
    artifact["path"] = binding["path"]
    return artifact, path


def _validate_passed_case(
    case_result: dict[str, Any],
    case: dict[str, Any],
    artifacts: dict[str, tuple[dict[str, Any], Path]],
    context: DescriptorContext,
    label: str,
) -> None:
    if case_result["failure"] is not None:
        raise CodecRunError(f"{label} passed result must not contain a failure")
    expected = case["expected"]
    if case["disposition"] == "rejected":
        if case_result["observed_outcome"] != "typed-rejection":
            raise CodecRunError(f"{label} must match the fixture's typed-rejection outcome")
        if artifacts or case_result["pixel_facts"] is not None or case_result["comparison"] is not None:
            raise CodecRunError(f"{label} passed rejection must not retain output artifacts or pixels")
        rejection = _validate_rejection(case_result["rejection"], f"{label}.rejection")
        if rejection != expected["rejection"]:
            raise CodecRunError(f"{label} rejection facts differ from the fixture expectation")
        return

    if case_result["rejection"] is not None:
        raise CodecRunError(
            f"{label} accepted fixture case cannot pass through a candidate-specific rejection"
        )
    if case_result["observed_outcome"] != expected["outcome"]:
        raise CodecRunError(f"{label} observed outcome differs from the accepted fixture outcome")
    expected_roles = {"observed-rgba", "observed-alpha"}
    if case["gate"] == "avif-encode":
        expected_roles.add("candidate-container")
    roles = {artifact[0]["role"] for artifact in artifacts.values()}
    if roles != expected_roles or len(artifacts) != len(expected_roles):
        raise CodecRunError(f"{label} must contain exactly the required accepted-output artifacts")
    by_role = {artifact[0]["role"]: artifact for artifact in artifacts.values()}
    facts = _validate_declared_pixel_facts(case_result["pixel_facts"], f"{label}.pixel_facts")
    rgba_artifact, rgba_path = by_role["observed-rgba"]
    alpha_artifact, alpha_path = by_role["observed-alpha"]
    _verify_raw_pixel_facts(
        rgba_path,
        alpha_path,
        rgba_artifact,
        alpha_artifact,
        facts,
        label,
    )
    expected_facts = expected["pixel_facts"]
    for key in ("width", "height", "orientation_contract", "color_contract", "alpha_contract"):
        if facts[key] != expected_facts[key]:
            raise CodecRunError(f"{label} pixel fact {key} differs from the fixture expectation")
    if case["gate"] == "avif-encode":
        reference_artifact, reference_path = _fixture_artifact(
            context, case["input_artifact_id"]
        )
    else:
        reference_artifact, reference_path = _fixture_artifact(
            context, expected["rgba_artifact_id"]
        )
    observed_comparison = _compare_rgba(
        rgba_path,
        rgba_artifact,
        reference_path,
        reference_artifact,
        label,
    )
    declared_comparison = _validate_observed_comparison(
        case_result["comparison"],
        f"{label}.comparison",
        facts["width"] * facts["height"],
    )
    if declared_comparison != observed_comparison:
        raise CodecRunError(f"{label} declared comparison does not match raw bytes")
    allowed = expected["comparison"]
    if not observed_comparison["dimensions_exact"] or not observed_comparison["alpha_exact"]:
        raise CodecRunError(f"{label} dimensions and alpha must be exact")
    if (
        "hidden-rgb-alpha-zero" in case["semantic_classes"]
        and not observed_comparison["hidden_rgb_exact"]
    ):
        raise CodecRunError(f"{label} did not preserve exact hidden RGB")
    if (
        observed_comparison["max_rgb_channel_delta"] > allowed["max_rgb_channel_delta"]
        or observed_comparison["rgb_absolute_error_sum"]
        > allowed["max_rgb_absolute_error_sum"]
    ):
        raise CodecRunError(f"{label} RGB result exceeds fixture comparison bounds")


def _validate_case_result(
    value: Any,
    index: int,
    context: DescriptorContext,
    root: Path,
    paths: dict[str, tuple[str, int]],
) -> tuple[str, str]:
    label = f"case_results[{index}]"
    case_result = _object(value, _CASE_RESULT_FIELDS, label)
    case_id = _identifier(case_result["case_id"], f"{label}.case_id")
    if case_id not in context.cases:
        raise CodecRunError(f"{label} references a case outside the run descriptor")
    status_value = case_result["status"]
    if status_value not in {"passed", "failed", "error", "not-run"}:
        raise CodecRunError(f"{label}.status is unsupported")
    if case_result["observed_outcome"] not in {
        "decoded-rgba8",
        "encoded-container-and-independent-rgba8",
        "typed-rejection",
        "runner-error",
        "not-run",
    }:
        raise CodecRunError(f"{label}.observed_outcome is unsupported")
    raw_artifacts = case_result["artifacts"]
    if not isinstance(raw_artifacts, list) or len(raw_artifacts) > 8:
        raise CodecRunError(f"{label}.artifacts must be a bounded array")
    artifacts: dict[str, tuple[dict[str, Any], Path]] = {}
    for artifact_index, raw_artifact in enumerate(raw_artifacts):
        artifact, path = _validate_result_artifact(
            raw_artifact, f"{label}.artifacts[{artifact_index}]", root, paths
        )
        artifact_id = artifact["artifact_id"]
        if artifact_id in artifacts:
            raise CodecRunError(f"{label} has duplicate artifact_id {artifact_id!r}")
        artifacts[artifact_id] = (artifact, path)
    if status_value == "passed":
        _validate_passed_case(
            case_result, context.cases[case_id], artifacts, context, label
        )
    else:
        if any(artifact[0]["role"] != "diagnostic-log" for artifact in artifacts.values()):
            raise CodecRunError(f"{label} non-passed results may retain diagnostic logs only")
        for key in ("pixel_facts", "comparison", "rejection"):
            if case_result[key] is not None:
                raise CodecRunError(f"{label} non-passed result must set {key} to null")
        if case_result["failure"] is None:
            raise CodecRunError(f"{label} non-passed result must contain a failure")
        _validate_failure(case_result["failure"], f"{label}.failure")
        expected_outcome = "not-run" if status_value == "not-run" else "runner-error"
        if case_result["observed_outcome"] != expected_outcome:
            raise CodecRunError(f"{label}.observed_outcome disagrees with its status")
        if status_value == "not-run" and artifacts:
            raise CodecRunError(f"{label} not-run result must not contain artifacts")
    return case_id, status_value


def decode_attestation(
    data: bytes,
    *,
    context: DescriptorContext,
    result_root: Path,
) -> dict[str, Any]:
    attestation = _object(
        _decode_json(data, "result attestation"), _ATTESTATION_FIELDS, "attestation"
    )
    if attestation["schema_version"] != 1 or attestation["attestation_id"] != ATTESTATION_ID:
        raise CodecRunError("result attestation identity/version is unsupported")
    if attestation["qualification_only"] is not True:
        raise CodecRunError("result attestation must remain qualification-only")
    if attestation["candidate_promotion_claim"] is not False:
        raise CodecRunError("a codec result attestation cannot claim candidate promotion")
    expected_run_id = f"bgdcq-{context.descriptor_sha256}"
    if attestation["run_id"] != expected_run_id:
        raise CodecRunError("attestation.run_id does not match the bound descriptor")
    descriptor_binding = _object(
        attestation["run_descriptor"], _DESCRIPTOR_BINDING_FIELDS, "run_descriptor"
    )
    if descriptor_binding["sha256"] != context.descriptor_sha256:
        raise CodecRunError("attestation run-descriptor hash mismatch")
    if descriptor_binding["size_bytes"] != len(context.descriptor_bytes):
        raise CodecRunError("attestation run-descriptor size mismatch")

    descriptor = context.descriptor
    expected_identity = {
        "candidate_id": descriptor["candidate"]["candidate_id"],
        "candidate_record_sha256": descriptor["candidate"]["candidate_record_sha256"],
        "candidate_contract_sha256": descriptor["candidate"]["candidate_contract_sha256"],
        "registry_sha256": descriptor["candidate"]["registry"]["sha256"],
        "fixture_manifest_sha256": descriptor["fixtures"]["manifest"]["sha256"],
        "fixture_artifact_root_sha256": descriptor["fixtures"]["artifact_root_sha256"],
        "producer_revision": descriptor["producer"]["application_revision"],
        "runner_sha256": descriptor["producer"]["runner"]["sha256"],
        "target": descriptor["producer"]["target"],
        "toolchain_sha256": descriptor["producer"]["toolchain_sha256"],
        "runtime_sha256": descriptor["producer"]["runtime_sha256"],
        "execution_options_sha256": descriptor["execution_options_sha256"],
    }
    resolved_identity = _object(
        attestation["resolved_identity"], _RESOLVED_FIELDS, "resolved_identity"
    )
    for key, expected in expected_identity.items():
        if resolved_identity[key] != expected:
            raise CodecRunError(f"resolved_identity.{key} differs from the run descriptor")

    started = _validate_timestamp(attestation["started_at_utc"], "started_at_utc")
    finished = _validate_timestamp(attestation["finished_at_utc"], "finished_at_utc")
    if finished < started:
        raise CodecRunError("finished_at_utc precedes started_at_utc")
    _integer(
        attestation["duration_milliseconds"],
        "duration_milliseconds",
        0,
        86_400_000,
    )

    root = _resolve_root(
        result_root, "result artifact root", repository_disjoint=True
    )
    if _is_contained(root, context.input_root) or _is_contained(context.input_root, root):
        raise CodecRunError("result and input roots must be disjoint")
    raw_results = attestation["case_results"]
    if not isinstance(raw_results, list) or not 1 <= len(raw_results) <= MAX_CASES:
        raise CodecRunError("case_results must be a bounded nonempty array")
    paths: dict[str, tuple[str, int]] = {}
    statuses: list[str] = []
    case_ids: list[str] = []
    for index, case_result in enumerate(raw_results):
        case_id, status_value = _validate_case_result(
            case_result, index, context, root, paths
        )
        case_ids.append(case_id)
        statuses.append(status_value)
    required_ids = list(context.cases)
    if case_ids != required_ids:
        raise CodecRunError("case_results must cover every descriptor case in sorted order")
    calculated_case_hash = case_results_sha256(raw_results)
    if attestation["case_results_sha256"] != calculated_case_hash:
        raise CodecRunError("case-result index hash mismatch")
    calculated_root_hash = result_artifact_root_sha256(raw_results)
    if attestation["result_artifacts_root_contract"] != RESULT_ROOT_CONTRACT:
        raise CodecRunError("result-artifact root contract is unsupported")
    if attestation["result_artifacts_root_sha256"] != calculated_root_hash:
        raise CodecRunError("result-artifact root hash mismatch")

    if all(status_value == "passed" for status_value in statuses):
        calculated_status = "passed"
    elif any(status_value in {"failed", "error"} for status_value in statuses):
        calculated_status = "failed"
    else:
        calculated_status = "incomplete"
    if attestation["run_status"] != calculated_status:
        raise CodecRunError("run_status disagrees with per-case statuses")
    eligible = False
    if attestation["promotion_evidence_eligible"] is not False:
        raise CodecRunError(
            "qualification result v1 must set promotion_evidence_eligible=false; "
            "diagnostic passes are not promotion evidence"
        )
    calculated_attestation_hash = attestation_sha256(attestation)
    if attestation["attestation_sha256"] != calculated_attestation_hash:
        raise CodecRunError("attestation self-hash mismatch")
    return attestation


def load_attestation(
    path: Path,
    *,
    context: DescriptorContext,
    result_root: Path,
) -> dict[str, Any]:
    return decode_attestation(
        _regular_json_file(path, "result attestation"),
        context=context,
        result_root=result_root,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("descriptor", type=Path)
    parser.add_argument(
        "--input-root",
        required=True,
        type=Path,
        help="immutable root containing every descriptor-bound input and fixture root",
    )
    parser.add_argument("--attestation", type=Path)
    parser.add_argument(
        "--result-root",
        type=Path,
        help="immutable root containing every attestation-bound result artifact",
    )
    arguments = parser.parse_args(argv)
    if (arguments.attestation is None) != (arguments.result_root is None):
        parser.error("--attestation and --result-root must be supplied together")
    try:
        context = load_descriptor(arguments.descriptor, input_root=arguments.input_root)
        if arguments.attestation is None:
            print(
                f"valid {DESCRIPTOR_ID}: mode={context.descriptor['run_mode']}, "
                f"cases={len(context.cases)}, descriptor_sha256={context.descriptor_sha256}, "
                "execution_observed=false, candidate_promoted=false"
            )
        else:
            attestation = load_attestation(
                arguments.attestation,
                context=context,
                result_root=arguments.result_root,
            )
            print(
                f"valid {ATTESTATION_ID}: status={attestation['run_status']}, "
                f"cases={len(attestation['case_results'])}, "
                f"promotion_evidence_eligible={str(attestation['promotion_evidence_eligible']).lower()}, "
                "candidate_promoted=false"
            )
    except CodecRunError as error:
        print(f"codec run validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
