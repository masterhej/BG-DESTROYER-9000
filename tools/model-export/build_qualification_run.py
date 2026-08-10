#!/usr/bin/env python3
"""Build a deterministic Rust qualification-run descriptor outside the repository."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from export_tools.corpus import CorpusError, load_manifest, validate_manifest


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.json"
METRIC_PROTOCOL = "bgd-alpha-quality-v1"
INFERENCE_VERSION = "1.28.0"
PREPROCESSING_CONTRACT = "bg-inference-oriented-rgb-v2"
POSTPROCESSING_CONTRACT = "bg-inference-final-alpha-u8-v1"
REMOVAL_STRENGTH = 50
MAX_MODEL_ARTIFACT_BYTES = 2 * 1024 * 1024 * 1024
MAX_RUNNER_ARTIFACT_BYTES = 1024 * 1024 * 1024
MAX_RUNNER_BUILD_MANIFEST_BYTES = 1024 * 1024
MAX_BOUND_MANIFEST_FILE_BYTES = 16 * 1024 * 1024
MAX_BOUND_MANIFEST_FILES = 64
MAX_BOUND_MANIFEST_TOTAL_BYTES = 64 * 1024 * 1024
_REVISION_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
RUNNER_BUILD_MANIFEST_BUNDLE_PATH = "runner-build-manifest.json"
_RESERVED_BUNDLE_PATHS = (
    "corpus-manifest.json",
    "run-descriptor.json",
    RUNNER_BUILD_MANIFEST_BUNDLE_PATH,
)


@dataclass(frozen=True)
class BoundManifestFile:
    """One exact root-manifest dependency copied into the external bundle."""

    path: str
    data: bytes
    sha256: str
    size_bytes: int


def _workspace_version() -> str:
    try:
        workspace = tomllib.loads((REPOSITORY_ROOT / "Cargo.toml").read_text("utf-8"))
        version = workspace["workspace"]["package"]["version"]
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError) as error:
        raise QualificationDescriptorError(
            f"cannot read the Rust workspace version: {error}"
        ) from error
    if not isinstance(version, str) or not version:
        raise QualificationDescriptorError("Rust workspace version must be a string")
    return version


class QualificationDescriptorError(RuntimeError):
    """Raised when descriptor inputs are unsafe, ambiguous, or inconsistent."""


def _absolute_without_resolving(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path.expanduser())))


def _reject_symlink_components(
    path: Path,
    *,
    label: str,
    allow_missing_final: bool = False,
) -> Path:
    absolute = _absolute_without_resolving(path)
    candidates = [*reversed(absolute.parents), absolute]
    for index, candidate in enumerate(candidates):
        try:
            metadata = candidate.lstat()
        except FileNotFoundError as error:
            if allow_missing_final and index + 1 == len(candidates):
                continue
            raise QualificationDescriptorError(
                f"cannot stat {label} path component {candidate}: {error}"
            ) from error
        except OSError as error:
            raise QualificationDescriptorError(
                f"cannot stat {label} path component {candidate}: {error}"
            ) from error
        if stat.S_ISLNK(metadata.st_mode):
            raise QualificationDescriptorError(
                f"{label} path must not traverse symbolic links"
            )
    return absolute


def _object_without_duplicate_keys(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise QualificationDescriptorError(f"duplicate JSON object key: {key!r}")
        value[key] = item
    return value


def _read_regular(path: Path, maximum: int, label: str) -> bytes:
    path = _reject_symlink_components(path, label=label)
    try:
        metadata = path.lstat()
    except OSError as error:
        raise QualificationDescriptorError(
            f"cannot stat {label} {path}: {error}"
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise QualificationDescriptorError(
            f"{label} must be a regular non-symlink file"
        )
    if metadata.st_size <= 0 or metadata.st_size > maximum:
        raise QualificationDescriptorError(f"{label} has an invalid or excessive size")
    data = bytearray()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                if len(data) + len(chunk) > maximum:
                    raise QualificationDescriptorError(
                        f"{label} grew beyond its maximum while it was read"
                    )
                data.extend(chunk)
    except OSError as error:
        raise QualificationDescriptorError(
            f"cannot read {label} {path}: {error}"
        ) from error
    if len(data) != metadata.st_size:
        raise QualificationDescriptorError(f"{label} changed while it was read")
    _reject_symlink_components(path, label=label)
    return bytes(data)


def _hash_regular(path: Path, maximum: int, label: str) -> tuple[str, int]:
    path = _reject_symlink_components(path, label=label)
    try:
        metadata = path.lstat()
    except OSError as error:
        raise QualificationDescriptorError(
            f"cannot stat {label} {path}: {error}"
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise QualificationDescriptorError(
            f"{label} must be a regular non-symlink file"
        )
    if metadata.st_size <= 0 or metadata.st_size > maximum:
        raise QualificationDescriptorError(f"{label} has an invalid or excessive size")
    digest = hashlib.sha256()
    observed = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(256 * 1024):
                observed += len(chunk)
                if observed > metadata.st_size:
                    raise QualificationDescriptorError(
                        f"{label} grew while it was read"
                    )
                digest.update(chunk)
    except OSError as error:
        raise QualificationDescriptorError(
            f"cannot read {label} {path}: {error}"
        ) from error
    if observed != metadata.st_size:
        raise QualificationDescriptorError(f"{label} changed while it was read")
    _reject_symlink_components(path, label=label)
    return digest.hexdigest(), observed


def _load_model_contract(path: Path) -> tuple[dict[str, Any], str, int]:
    data = _read_regular(path, 1024 * 1024, "model contract")
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QualificationDescriptorError(
            f"cannot parse model contract: {error}"
        ) from error
    if not isinstance(value, dict):
        raise QualificationDescriptorError("model contract must be a JSON object")
    for key in ("id", "sha256", "size_bytes"):
        if key not in value:
            raise QualificationDescriptorError(f"model contract is missing {key}")
    return value, hashlib.sha256(data).hexdigest(), len(data)


def _require_exact_keys(value: dict[str, Any], expected: set[str], label: str) -> None:
    actual = set(value)
    if actual != expected:
        raise QualificationDescriptorError(
            f"{label} has invalid fields: missing {sorted(expected - actual)}, "
            f"unexpected {sorted(actual - expected)}"
        )


def _require_text(value: Any, label: str, maximum: int = 16 * 1024) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or "\x00" in value
    ):
        raise QualificationDescriptorError(
            f"{label} must be non-empty UTF-8 without NUL bytes"
        )
    return value


def _load_runner_build_manifest(
    manifest_path: Path,
    runner_binary_path: Path,
) -> tuple[dict[str, Any], BoundManifestFile]:
    data = _read_regular(
        manifest_path,
        MAX_RUNNER_BUILD_MANIFEST_BYTES,
        "runner build manifest",
    )
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QualificationDescriptorError(
            f"cannot parse runner build manifest: {error}"
        ) from error
    if not isinstance(value, dict):
        raise QualificationDescriptorError("runner build manifest must be an object")
    _require_exact_keys(value, {"schema_version", "application", "runner", "runtime"}, "runner build manifest")
    if value["schema_version"] != 1 or value["application"] != "bg-destroyer-9000":
        raise QualificationDescriptorError("runner build manifest identity is invalid")

    runner = value["runner"]
    if not isinstance(runner, dict):
        raise QualificationDescriptorError("runner build manifest runner must be an object")
    _require_exact_keys(
        runner,
        {
            "crate_name",
            "version",
            "revision",
            "revision_binding",
            "target_triple",
            "build_profile",
            "rustc_version",
            "artifact_sha256",
            "artifact_size_bytes",
        },
        "runner build manifest runner",
    )
    if runner["crate_name"] != "bg-qualification" or runner["version"] != _workspace_version():
        raise QualificationDescriptorError("runner package identity is invalid")
    revision = runner["revision"]
    if not isinstance(revision, str) or not _REVISION_PATTERN.fullmatch(revision):
        raise QualificationDescriptorError("runner revision must be a lowercase immutable hash")
    unbound = revision == "0" * 40
    expected_revision_binding = (
        "unbound-development" if unbound else "embedded-build-revision"
    )
    if runner["revision_binding"] != expected_revision_binding:
        raise QualificationDescriptorError("runner revision binding is inconsistent")
    for key in ("target_triple", "build_profile", "rustc_version"):
        _require_text(runner[key], f"runner.{key}", 1024)
    binary_sha256, binary_size = _hash_regular(
        runner_binary_path,
        MAX_RUNNER_ARTIFACT_BYTES,
        "qualification runner binary",
    )
    if (
        runner["artifact_sha256"] != binary_sha256
        or runner["artifact_size_bytes"] != binary_size
    ):
        raise QualificationDescriptorError(
            "runner binary identity differs from its build manifest"
        )

    runtime = value["runtime"]
    if not isinstance(runtime, dict):
        raise QualificationDescriptorError("runner runtime must be an object")
    _require_exact_keys(
        runtime,
        {
            "engine",
            "version",
            "device",
            "queried_build_info",
            "rust_binding",
            "rust_binding_version",
            "api_version",
            "linkage",
            "execution_provider",
            "device_selection",
            "provider_options",
            "session_options",
            "source",
        },
        "runner runtime",
    )
    expected_runtime = {
        "engine": "onnxruntime",
        "version": INFERENCE_VERSION,
        "device": "cpu",
        "rust_binding": "ort",
        "rust_binding_version": "2.0.0-rc.13",
        "api_version": 27,
        "execution_provider": "CPUExecutionProvider",
        "device_selection": "explicit-ort-cpu-ep-device",
    }
    for key, expected in expected_runtime.items():
        if runtime[key] != expected:
            raise QualificationDescriptorError(
                f"runner runtime {key} must be {expected!r}"
            )
    _require_text(runtime["queried_build_info"], "runtime.queried_build_info")
    provider_options = runtime["provider_options"]
    if not isinstance(provider_options, dict):
        raise QualificationDescriptorError("runtime.provider_options must be an object")
    _require_exact_keys(provider_options, {"cpu_arena"}, "runtime.provider_options")
    if provider_options["cpu_arena"] is not True:
        raise QualificationDescriptorError("runtime CPU arena must be explicitly enabled")
    session_options = runtime["session_options"]
    if not isinstance(session_options, dict):
        raise QualificationDescriptorError("runtime.session_options must be an object")
    _require_exact_keys(
        session_options,
        {"graph_optimization_level", "intra_threads_policy", "intra_threads"},
        "runtime.session_options",
    )
    if (
        session_options["graph_optimization_level"] != "level3"
        or session_options["intra_threads_policy"]
        != "logical-cpus-minus-one-clamped-1-8"
        or not isinstance(session_options["intra_threads"], int)
        or isinstance(session_options["intra_threads"], bool)
        or not 1 <= session_options["intra_threads"] <= 8
    ):
        raise QualificationDescriptorError("runtime session options are invalid")
    source = runtime["source"]
    if not isinstance(source, dict):
        raise QualificationDescriptorError("runtime.source must be an object")
    _require_exact_keys(
        source,
        {"binding", "kind", "locator", "revision", "sha256", "build_flags"},
        "runtime.source",
    )
    if source["binding"] == "unbound-development":
        if runtime["linkage"] != "unrecorded-development" or any(
            source[key] is not None
            for key in ("kind", "locator", "revision", "sha256", "build_flags")
        ):
            raise QualificationDescriptorError(
                "unbound runtime source metadata is inconsistent"
            )
    elif source["binding"] == "embedded-build-metadata":
        if runtime["linkage"] != "static":
            raise QualificationDescriptorError(
                "bound qualification runtime must be statically linked"
            )
        _require_text(source["kind"], "runtime.source.kind", 256)
        _require_text(source["locator"], "runtime.source.locator", 4096)
        _require_text(source["build_flags"], "runtime.source.build_flags")
        if not isinstance(source["revision"], str) or not _REVISION_PATTERN.fullmatch(
            source["revision"]
        ):
            raise QualificationDescriptorError("runtime source revision is invalid")
        queried_commit = next(
            (
                item.strip().removeprefix("git-commit-id=")
                for item in runtime["queried_build_info"].split(",")
                if item.strip().startswith("git-commit-id=")
            ),
            None,
        )
        if (
            queried_commit is None
            or len(queried_commit) < 7
            or any(character not in "0123456789abcdef" for character in queried_commit)
            or not source["revision"].startswith(queried_commit)
        ):
            raise QualificationDescriptorError(
                "declared runtime source revision contradicts queried build info"
            )
        if not isinstance(source["sha256"], str) or not _SHA256_PATTERN.fullmatch(
            source["sha256"]
        ):
            raise QualificationDescriptorError("runtime source SHA-256 is invalid")
    else:
        raise QualificationDescriptorError("runtime source binding is invalid")

    return value, BoundManifestFile(
        path=RUNNER_BUILD_MANIFEST_BUNDLE_PATH,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


def _safe_bundle_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise QualificationDescriptorError(f"{label} must be a non-empty string")
    if "\\" in value or "\x00" in value:
        raise QualificationDescriptorError(
            f"{label} must use a safe forward-slash relative path"
        )
    path = PurePosixPath(value)
    if value.startswith("/") or path.is_absolute():
        raise QualificationDescriptorError(f"{label} must be relative")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise QualificationDescriptorError(f"{label} contains an unsafe path component")
    if ":" in path.parts[0]:
        raise QualificationDescriptorError(f"{label} must not be drive-qualified")
    return value


def _bound_manifest_files(
    manifest_path: Path, manifest_bytes: bytes
) -> tuple[BoundManifestFile, ...]:
    """Read and verify every external file bound by the exact root manifest bytes."""

    try:
        root = json.loads(
            manifest_bytes.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
        )
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QualificationDescriptorError(
            f"cannot parse exact root manifest bytes: {error}"
        ) from error
    if not isinstance(root, dict):
        raise QualificationDescriptorError("root manifest must be a JSON object")

    bindings: list[tuple[str, str, int | None, str]] = []
    for key in ("metric_contract", "exact_alpha_attestation_registry"):
        binding = root.get(key)
        if not isinstance(binding, dict):
            raise QualificationDescriptorError(f"root manifest {key} must be an object")
        path = _safe_bundle_path(binding.get("path"), f"root manifest {key}.path")
        digest = binding.get("sha256")
        size = binding.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise QualificationDescriptorError(
                f"root manifest {key}.size_bytes must be a positive integer"
            )
        bindings.append((path, digest, size, key))

    catalogs = root.get("catalogs")
    if not isinstance(catalogs, list):
        raise QualificationDescriptorError("root manifest catalogs must be an array")
    for index, binding in enumerate(catalogs):
        label = f"root manifest catalogs[{index}]"
        if not isinstance(binding, dict):
            raise QualificationDescriptorError(f"{label} must be an object")
        if set(binding) != {"path", "sha256"}:
            raise QualificationDescriptorError(
                f"{label} must contain only path and sha256"
            )
        path = _safe_bundle_path(binding.get("path"), f"{label}.path")
        bindings.append((path, binding.get("sha256"), None, label))
    if len(bindings) > MAX_BOUND_MANIFEST_FILES:
        raise QualificationDescriptorError(
            f"root manifest exceeds the {MAX_BOUND_MANIFEST_FILES}-file dependency limit"
        )

    # Seed collision checks with the two files written directly by this builder.
    claimed: dict[str, str] = {
        path.casefold(): path for path in _RESERVED_BUNDLE_PATHS
    }
    for path, _, _, label in bindings:
        folded = path.casefold()
        if folded in claimed:
            raise QualificationDescriptorError(
                f"duplicate case-folded bundle path {path!r} conflicts with "
                f"{claimed[folded]!r}"
            )
        parts = path.split("/")
        folded_parts = [part.casefold() for part in parts]
        for boundary in range(1, len(parts)):
            ancestor = "/".join(folded_parts[:boundary])
            if ancestor in claimed:
                raise QualificationDescriptorError(
                    f"bundle path {path!r} descends through file {claimed[ancestor]!r}"
                )
        for previous_folded, previous in claimed.items():
            if previous_folded.startswith(f"{folded}/"):
                raise QualificationDescriptorError(
                    f"bundle path {path!r} is a file ancestor of {previous!r}"
                )
        claimed[folded] = path

    manifest_directory = manifest_path.parent
    files: list[BoundManifestFile] = []
    cumulative_size = len(manifest_bytes)
    for path, expected_sha256, expected_size, label in bindings:
        if not isinstance(expected_sha256, str) or not _SHA256_PATTERN.fullmatch(
            expected_sha256
        ):
            raise QualificationDescriptorError(
                f"{label}.sha256 must be lowercase SHA-256"
            )
        source = manifest_directory.joinpath(*PurePosixPath(path).parts)
        data = _read_regular(
            source,
            MAX_BOUND_MANIFEST_FILE_BYTES,
            f"bound manifest file {path}",
        )
        actual_sha256 = hashlib.sha256(data).hexdigest()
        if actual_sha256 != expected_sha256:
            raise QualificationDescriptorError(
                f"bound manifest file hash mismatch for {path}: "
                f"expected {expected_sha256}, got {actual_sha256}"
            )
        if expected_size is not None and len(data) != expected_size:
            raise QualificationDescriptorError(
                f"bound manifest file size mismatch for {path}: "
                f"expected {expected_size}, got {len(data)}"
            )
        cumulative_size += len(data)
        if cumulative_size > MAX_BOUND_MANIFEST_TOTAL_BYTES:
            raise QualificationDescriptorError(
                "root manifest dependencies exceed the "
                f"{MAX_BOUND_MANIFEST_TOTAL_BYTES}-byte cumulative limit"
            )
        files.append(
            BoundManifestFile(
                path=path,
                data=data,
                sha256=actual_sha256,
                size_bytes=len(data),
            )
        )
    return tuple(files)


def _oriented_dimensions(artifact: dict[str, Any]) -> tuple[int, int]:
    width = artifact["width"]
    height = artifact["height"]
    if artifact["exif_orientation"] in {5, 6, 7, 8}:
        return height, width
    return width, height


def build_descriptor(
    *,
    manifest_path: Path,
    model_contract_path: Path,
    model_artifact_path: Path,
    runner_build_manifest_path: Path,
    runner_binary_path: Path,
    selected_case_ids: set[str] | None,
) -> tuple[dict[str, Any], bytes, BoundManifestFile]:
    manifest_path = _reject_symlink_components(manifest_path, label="root manifest")
    model_contract_path = _reject_symlink_components(
        model_contract_path, label="model contract"
    )
    model_artifact_path = _reject_symlink_components(
        model_artifact_path, label="model artifact"
    )
    runner_build_manifest_path = _reject_symlink_components(
        runner_build_manifest_path, label="runner build manifest"
    )
    runner_binary_path = _reject_symlink_components(
        runner_binary_path, label="qualification runner binary"
    )
    runner_manifest, runner_manifest_file = _load_runner_build_manifest(
        runner_build_manifest_path, runner_binary_path
    )
    manifest_bytes = _read_regular(manifest_path, 16 * 1024 * 1024, "root manifest")
    # Validate the dependency set from these exact bytes before the normalized loader
    # expands it. This prevents a caller of build_descriptor() from bypassing the bundle
    # identity checks merely because it does not need the returned file payloads.
    _bound_manifest_files(manifest_path, manifest_bytes)
    try:
        manifest = load_manifest(manifest_path)
        validate_manifest(manifest)
    except CorpusError as error:
        raise QualificationDescriptorError(
            f"invalid corpus manifest: {error}"
        ) from error
    manifest_after_load = _read_regular(
        manifest_path, 16 * 1024 * 1024, "root manifest"
    )
    if manifest_after_load != manifest_bytes:
        raise QualificationDescriptorError(
            "root manifest changed while its bound metadata was loaded"
        )
    if manifest["metric_protocol"] != METRIC_PROTOCOL:
        raise QualificationDescriptorError("unsupported corpus metric protocol")

    contract, contract_sha256, contract_size = _load_model_contract(model_contract_path)
    artifact_sha256, artifact_size = _hash_regular(
        model_artifact_path, MAX_MODEL_ARTIFACT_BYTES, "model artifact"
    )
    if contract["sha256"] != artifact_sha256 or contract["size_bytes"] != artifact_size:
        raise QualificationDescriptorError(
            "model artifact identity differs from the qualification contract"
        )

    artifacts = {artifact["id"]: artifact for artifact in manifest["artifacts"]}
    all_case_ids = {case["id"] for case in manifest["cases"]}
    requested = selected_case_ids or all_case_ids
    unknown = sorted(requested - all_case_ids)
    if unknown:
        raise QualificationDescriptorError(f"unknown selected case IDs: {unknown}")
    if not requested:
        raise QualificationDescriptorError("at least one case must be selected")
    cases: list[dict[str, Any]] = []
    for case in sorted(manifest["cases"], key=lambda row: row["id"]):
        if case["id"] not in requested:
            continue
        input_artifact = artifacts[case["input"]]
        output_width, output_height = _oriented_dimensions(input_artifact)
        cases.append(
            {
                "id": case["id"],
                "input_path": input_artifact["cache_path"],
                "input_sha256": input_artifact["sha256"],
                "input_size_bytes": input_artifact["size_bytes"],
                "output_width": output_width,
                "output_height": output_height,
            }
        )
    descriptor = (
        {
            "schema_version": 2,
            "producer_version": _workspace_version(),
            "producer_revision": runner_manifest["runner"]["revision"],
            "runner": {
                "build_manifest_path": RUNNER_BUILD_MANIFEST_BUNDLE_PATH,
                "build_manifest_sha256": runner_manifest_file.sha256,
                "build_manifest_size_bytes": runner_manifest_file.size_bytes,
            },
            "corpus": {
                "id": manifest["corpus_id"],
                "manifest_path": "corpus-manifest.json",
                "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "manifest_size_bytes": len(manifest_bytes),
            },
            "metric_protocol": METRIC_PROTOCOL,
            "inference_version": INFERENCE_VERSION,
            "preprocessing_contract": PREPROCESSING_CONTRACT,
            "postprocessing_contract": POSTPROCESSING_CONTRACT,
            "removal_strength": REMOVAL_STRENGTH,
            "model": {
                "id": contract["id"],
                "contract_sha256": contract_sha256,
                "contract_size_bytes": contract_size,
                "artifact_sha256": artifact_sha256,
                "artifact_size_bytes": artifact_size,
            },
            "cases": cases,
        },
        manifest_bytes,
        runner_manifest_file,
    )
    return descriptor


def build_bundle(
    *,
    manifest_path: Path,
    model_contract_path: Path,
    model_artifact_path: Path,
    runner_build_manifest_path: Path,
    runner_binary_path: Path,
    selected_case_ids: set[str] | None,
) -> tuple[dict[str, Any], bytes, tuple[BoundManifestFile, ...]]:
    """Build a descriptor plus the exact self-contained corpus metadata bundle."""

    descriptor, manifest_bytes, runner_manifest_file = build_descriptor(
        manifest_path=manifest_path,
        model_contract_path=model_contract_path,
        model_artifact_path=model_artifact_path,
        runner_build_manifest_path=runner_build_manifest_path,
        runner_binary_path=runner_binary_path,
        selected_case_ids=selected_case_ids,
    )
    bound_files = _bound_manifest_files(
        _reject_symlink_components(manifest_path, label="root manifest"),
        manifest_bytes,
    )
    return descriptor, manifest_bytes, (*bound_files, runner_manifest_file)


def _prepare_output(path: Path) -> Path:
    resolved = _reject_symlink_components(
        path, label="output directory", allow_missing_final=True
    )
    try:
        resolved.relative_to(REPOSITORY_ROOT)
    except ValueError:
        pass
    else:
        raise QualificationDescriptorError(
            "qualification descriptor output must be outside the repository"
        )
    if resolved.exists():
        metadata = resolved.lstat()
        if not stat.S_ISDIR(metadata.st_mode) or resolved.is_symlink():
            raise QualificationDescriptorError("output must be a non-symlink directory")
        if any(resolved.iterdir()):
            raise QualificationDescriptorError("output directory must be empty")
    else:
        resolved.mkdir()
    _reject_symlink_components(resolved, label="output directory")
    return resolved


def _write_new_atomic(path: Path, data: bytes) -> None:
    path = _reject_symlink_components(
        path, label="output artifact", allow_missing_final=True
    )
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, path, follow_symlinks=False)
    finally:
        temporary.unlink(missing_ok=True)


def _write_bound_manifest_file(output: Path, artifact: BoundManifestFile) -> None:
    """Create safe nested parents and atomically copy one bound manifest file."""

    relative_path = _safe_bundle_path(artifact.path, "bound manifest output path")
    current = output
    for part in PurePosixPath(relative_path).parts[:-1]:
        current /= part
        try:
            current.mkdir()
        except FileExistsError:
            metadata = current.lstat()
            if not stat.S_ISDIR(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode):
                raise QualificationDescriptorError(
                    f"bound manifest parent must be a non-symlink directory: {current}"
                )
        _reject_symlink_components(current, label="bound manifest parent")
    _write_new_atomic(
        output.joinpath(*PurePosixPath(relative_path).parts), artifact.data
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--model-contract", type=Path, required=True)
    parser.add_argument("--model-artifact", type=Path, required=True)
    parser.add_argument("--runner-build-manifest", type=Path, required=True)
    parser.add_argument("--runner-binary", type=Path, required=True)
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--output-directory", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        descriptor, manifest_bytes, bound_files = build_bundle(
            manifest_path=arguments.manifest,
            model_contract_path=arguments.model_contract,
            model_artifact_path=arguments.model_artifact,
            runner_build_manifest_path=arguments.runner_build_manifest,
            runner_binary_path=arguments.runner_binary,
            selected_case_ids=set(arguments.case_id) or None,
        )
        output = _prepare_output(arguments.output_directory)
        # Dependencies land first. The exact root manifest is written only after every
        # path it binds exists, and the run descriptor is the final completion marker.
        for artifact in bound_files:
            _write_bound_manifest_file(output, artifact)
        _write_new_atomic(output / "corpus-manifest.json", manifest_bytes)
        descriptor_bytes = (json.dumps(descriptor, indent=2) + "\n").encode("utf-8")
        _write_new_atomic(output / "run-descriptor.json", descriptor_bytes)
    except (QualificationDescriptorError, OSError) as error:
        print(f"qualification descriptor error: {error}")
        return 2
    print(f"wrote {len(descriptor['cases'])} cases to {output / 'run-descriptor.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
