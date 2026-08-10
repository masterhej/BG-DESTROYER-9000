#!/usr/bin/env python3
"""Inventory legal-notice source files from the exact pinned AVIF archives.

This is a qualification-only, diagnostic exporter.  It does not interpret the
files it finds, decide which files apply to a build, approve redistribution or
patent terms, produce an SBOM, or make a codec-promotion claim.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import stat
import sys
import tarfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

import validate_registry
import verified_files


SCRIPT_PATH = Path(__file__).resolve()
REPOSITORY_ROOT = SCRIPT_PATH.parents[2]
REGISTRY_PATH = REPOSITORY_ROOT / "codecs" / "candidates.json"
REGISTRY_VALIDATOR_PATH = SCRIPT_PATH.parent / "validate_registry.py"
VERIFIED_FILES_PATH = SCRIPT_PATH.parent / "verified_files.py"
CANDIDATE_ID = "avif-libavif-1.4.2-dav1d-1.5.3-libaom-3.14.1"
INVENTORY_ID = "bgd-avif-source-legal-inventory-v1"
SELECTION_CONTRACT = "bgd-source-legal-filename-selection-v1"
MEMBER_INDEX_CONTRACT = "bgd-tar-member-index-archive-order-jsonl-v1"

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 100_000
MAX_EXPANDED_BYTES = 2_000_000_000
MAX_REGULAR_MEMBER_BYTES = 16 * 1024 * 1024
MAX_SELECTED_MEMBER_BYTES = 2 * 1024 * 1024
MAX_SELECTED_TOTAL_BYTES = 32 * 1024 * 1024
MAX_MEMBER_PATH_BYTES = 4096
MAX_TOOL_SOURCE_BYTES = 8 * 1024 * 1024
MAX_PYTHON_EXECUTABLE_BYTES = 256 * 1024 * 1024


class InventoryError(RuntimeError):
    """The diagnostic inventory must fail closed."""


@dataclass(frozen=True)
class SourceSpec:
    component_id: str
    name: str
    role: str
    version: str
    immutable_revision: str
    source_url: str
    archive_url: str
    archive_sha256: str
    archive_size_bytes: int
    license_expression: str
    license_url: str
    top_level: str
    required_notice_paths: tuple[str, ...]


SOURCE_SPECS: dict[str, SourceSpec] = {
    "libavif": SourceSpec(
        component_id="libavif",
        name="libavif",
        role="avif-container-api",
        version="1.4.2",
        immutable_revision="c5240fc79fe5c2407e10afd35f5505ef6333ea49",
        source_url=(
            "https://github.com/AOMediaCodec/libavif/commit/"
            "c5240fc79fe5c2407e10afd35f5505ef6333ea49"
        ),
        archive_url=(
            "https://github.com/AOMediaCodec/libavif/archive/"
            "c5240fc79fe5c2407e10afd35f5505ef6333ea49.tar.gz"
        ),
        archive_sha256=(
            "5e9aa73e43af8021a57d744712ee0bc145267863afb7c9b118723a15dbd4cfbf"
        ),
        archive_size_bytes=14_677_263,
        license_expression="BSD-2-Clause",
        license_url=(
            "https://github.com/AOMediaCodec/libavif/blob/"
            "c5240fc79fe5c2407e10afd35f5505ef6333ea49/LICENSE"
        ),
        top_level="libavif-c5240fc79fe5c2407e10afd35f5505ef6333ea49",
        required_notice_paths=("LICENSE",),
    ),
    "dav1d": SourceSpec(
        component_id="dav1d",
        name="dav1d",
        role="av1-decoder",
        version="1.5.3",
        immutable_revision="b546257f770768b2c88258c533da38b91a06f737",
        source_url=(
            "https://code.videolan.org/videolan/dav1d/-/commit/"
            "b546257f770768b2c88258c533da38b91a06f737"
        ),
        archive_url=(
            "https://downloads.videolan.org/pub/videolan/dav1d/1.5.3/"
            "dav1d-1.5.3.tar.xz"
        ),
        archive_sha256=(
            "732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011"
        ),
        archive_size_bytes=1_022_836,
        license_expression="BSD-2-Clause",
        license_url=(
            "https://code.videolan.org/videolan/dav1d/-/blob/"
            "b546257f770768b2c88258c533da38b91a06f737/COPYING"
        ),
        top_level="dav1d-1.5.3",
        required_notice_paths=("COPYING", "doc/PATENTS"),
    ),
    "libaom": SourceSpec(
        component_id="libaom",
        name="libaom",
        role="av1-encoder",
        version="3.14.1",
        immutable_revision="03087864cf4bea6abb0d28f95cf7843511413d8f",
        source_url=(
            "https://aomedia.googlesource.com/aom/+/"
            "03087864cf4bea6abb0d28f95cf7843511413d8f"
        ),
        archive_url=(
            "https://storage.googleapis.com/aom-releases/libaom-3.14.1.tar.gz"
            "?generation=1779477091458380"
        ),
        archive_sha256=(
            "44bf90dbd23e734d50e70a8c41c285193922938bd0d3bc2ee56764d181d55ef5"
        ),
        archive_size_bytes=6_368_868,
        license_expression="BSD-2-Clause",
        license_url=(
            "https://aomedia.googlesource.com/aom/+/"
            "03087864cf4bea6abb0d28f95cf7843511413d8f/LICENSE"
        ),
        top_level="libaom-3.14.1",
        required_notice_paths=("LICENSE", "PATENTS"),
    ),
}


def canonical_json_bytes(value: Any, *, newline: bool = False) -> bytes:
    suffix = "\n" if newline else ""
    return (
        json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + suffix
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def object_sha256(value: Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def _identity(data: bytes, *, path: str) -> dict[str, Any]:
    return {
        "path": path,
        "sha256": sha256_bytes(data),
        "size_bytes": len(data),
    }


def _read_source_file(path: Path, label: str, *, maximum: int) -> bytes:
    try:
        return verified_files.read_verified_bytes(
            path,
            label,
            maximum=maximum,
            minimum=1,
        )
    except verified_files.VerifiedFileError as error:
        raise InventoryError(str(error)) from error


def _require_exact_import(module: Any, expected: Path, label: str) -> None:
    origin = getattr(module, "__file__", None)
    if origin is None:
        raise InventoryError(f"{label} has no source-file identity")
    try:
        observed = Path(origin).resolve(strict=True)
        expected_resolved = expected.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InventoryError(f"cannot resolve {label} source: {error}") from error
    if observed != expected_resolved:
        raise InventoryError(
            f"{label} was imported from {observed}, expected {expected_resolved}"
        )


def producer_identity() -> dict[str, Any]:
    _require_exact_import(
        validate_registry, REGISTRY_VALIDATOR_PATH, "codec registry validator"
    )
    _require_exact_import(
        verified_files, VERIFIED_FILES_PATH, "verified-file reader"
    )
    sources: dict[str, dict[str, Any]] = {}
    for label, path in (
        ("driver", SCRIPT_PATH),
        ("registry_validator", REGISTRY_VALIDATOR_PATH),
        ("verified_file_reader", VERIFIED_FILES_PATH),
    ):
        data = _read_source_file(path, label, maximum=MAX_TOOL_SOURCE_BYTES)
        sources[label] = _identity(
            data, path=path.relative_to(REPOSITORY_ROOT).as_posix()
        )

    try:
        python_path = Path(sys.executable).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InventoryError(
            f"cannot resolve the Python executable: {error}"
        ) from error
    python_data = _read_source_file(
        python_path, "Python executable", maximum=MAX_PYTHON_EXECUTABLE_BYTES
    )

    tarfile_origin = getattr(tarfile, "__file__", None)
    if tarfile_origin is None:
        raise InventoryError("tarfile has no source-file identity")
    try:
        tarfile_path = Path(tarfile_origin).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InventoryError(f"cannot resolve tarfile source: {error}") from error
    tarfile_data = _read_source_file(
        tarfile_path, "tarfile module", maximum=MAX_TOOL_SOURCE_BYTES
    )

    return {
        "inventory_id": INVENTORY_ID,
        "source_files": dict(sorted(sources.items())),
        "runtime": {
            "implementation": sys.implementation.name,
            "python_version": platform.python_version(),
            "python_executable": _identity(
                python_data, path=python_path.name
            ),
            "tarfile_module": _identity(
                tarfile_data, path=tarfile_path.name
            ),
            "transitive_python_runtime_fully_content_addressed": False,
        },
    }


def _component_contract(spec: SourceSpec) -> dict[str, Any]:
    return {
        "component_id": spec.component_id,
        "name": spec.name,
        "role": spec.role,
        "version": spec.version,
        "source_url": spec.source_url,
        "immutable_revision": spec.immutable_revision,
        "source_archive": {
            "url": spec.archive_url,
            "sha256": spec.archive_sha256,
            "size_bytes": spec.archive_size_bytes,
        },
        "license_expression": spec.license_expression,
        "license_url": spec.license_url,
    }


def load_registry_binding() -> tuple[dict[str, Any], dict[str, Any]]:
    registry_data = _read_source_file(
        REGISTRY_PATH,
        "codec candidate registry",
        maximum=validate_registry.MAX_REGISTRY_BYTES,
    )
    try:
        registry = validate_registry.decode_registry(
            registry_data, evidence_root=REPOSITORY_ROOT
        )
    except validate_registry.CodecRegistryError as error:
        raise InventoryError(f"codec candidate registry is invalid: {error}") from error

    matches = [
        candidate
        for candidate in registry["candidates"]
        if candidate["candidate_id"] == CANDIDATE_ID
    ]
    if len(matches) != 1:
        raise InventoryError(
            f"registry must contain exactly one {CANDIDATE_ID!r} candidate"
        )
    candidate = matches[0]
    if candidate["release_runnable"] is not False:
        raise InventoryError(
            "the source-inventory candidate must not be release-runnable"
        )
    interlock = registry["promotion_interlock"]
    if (
        interlock["promotion_enabled"] is not False
        or interlock["evidence_payload_validation"] != "incomplete"
    ):
        raise InventoryError(
            "the diagnostic inventory requires the closed v1 interlock"
        )

    observed_components = {
        component["component_id"]: component
        for component in candidate["source_components"]
    }
    if set(observed_components) != set(SOURCE_SPECS):
        raise InventoryError("candidate source component set changed")
    for component_id, spec in SOURCE_SPECS.items():
        observed = dict(observed_components[component_id])
        observed.pop("required_build_options")
        if observed != _component_contract(spec):
            raise InventoryError(
                f"candidate immutable source contract changed for {component_id}"
            )

    legal_status = {
        gate: {
            "status": value["status"],
            "reviewer_present": value["reviewer"] is not None,
            "evidence_count": len(value["evidence"]),
        }
        for gate, value in sorted(candidate["legal_reviews"].items())
    }
    binding = {
        "registry": {
            **_identity(
                registry_data,
                path=REGISTRY_PATH.relative_to(REPOSITORY_ROOT).as_posix(),
            ),
            "registry_id": registry["registry_id"],
            "schema_version": registry["schema_version"],
            "record_hash_contract": registry["record_hash_contract"],
            "release_runnable": registry["release_runnable"],
            "promotion_interlock": interlock,
        },
        "candidate": {
            "candidate_id": candidate["candidate_id"],
            "record_sha256": candidate["record_sha256"],
            "computed_record_sha256": validate_registry.record_sha256(candidate),
            "promotion_state": candidate["promotion_state"],
            "release_runnable": candidate["release_runnable"],
            "legal_review_status": legal_status,
            "legal_reviews_sha256": object_sha256(candidate["legal_reviews"]),
        },
    }
    return candidate, binding


def _lexically_normal_absolute(raw_path: str, label: str) -> Path:
    if not raw_path or "\x00" in raw_path:
        raise InventoryError(f"{label} path is empty or contains NUL")
    path = Path(raw_path)
    if not path.is_absolute():
        raise InventoryError(f"{label} path must be absolute")
    if str(path) != raw_path or any(part in {".", ".."} for part in path.parts):
        raise InventoryError(f"{label} path must be lexically normalized")
    return path


def _reject_symlink_components(
    path: Path, label: str, *, leaf_may_be_missing: bool
) -> None:
    current = Path(path.anchor)
    parts = path.parts[1:]
    for index, part in enumerate(parts):
        current /= part
        is_leaf = index == len(parts) - 1
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            if is_leaf and leaf_may_be_missing:
                return
            raise InventoryError(f"{label} path component does not exist: {current}")
        except OSError as error:
            raise InventoryError(
                f"cannot inspect {label} path component: {error}"
            ) from error
        if stat.S_ISLNK(metadata.st_mode):
            raise InventoryError(f"{label} path must not contain symlink components")


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def read_archive(raw_path: str, spec: SourceSpec) -> bytes:
    path = _lexically_normal_absolute(raw_path, f"{spec.component_id} archive")
    _reject_symlink_components(
        path, f"{spec.component_id} archive", leaf_may_be_missing=False
    )
    try:
        resolved = path.resolve(strict=True)
        repository = REPOSITORY_ROOT.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InventoryError(
            f"cannot resolve {spec.component_id} archive path: {error}"
        ) from error
    if resolved != path:
        raise InventoryError(f"{spec.component_id} archive path changed when resolved")
    if _is_within(resolved, repository):
        raise InventoryError(
            f"{spec.component_id} archive must be outside the repository"
        )
    try:
        return verified_files.read_verified_bytes(
            path,
            f"{spec.component_id} source archive",
            maximum=MAX_ARCHIVE_BYTES,
            minimum=1,
            expected_size=spec.archive_size_bytes,
            expected_sha256=spec.archive_sha256,
        )
    except verified_files.VerifiedFileError as error:
        raise InventoryError(str(error)) from error


def classify_notice_path(source_relative_path: str) -> str | None:
    basename = PurePosixPath(source_relative_path).name.casefold()
    if basename == "readme.libaom":
        return "third-party-readme-notice"
    for stem, classification in (
        ("license", "license"),
        ("copying", "license"),
        ("copyright", "copyright"),
        ("patents", "patent"),
        ("patent", "patent"),
        ("notice", "notice"),
        ("authors", "attribution-roster"),
        ("contributors", "attribution-roster"),
    ):
        if basename == stem or basename.startswith((f"{stem}.", f"{stem}-")):
            return classification
    return None


def _canonical_member_path(name: str, spec: SourceSpec) -> tuple[str, str | None]:
    try:
        encoded = name.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InventoryError(
            f"{spec.component_id} archive member path is not valid UTF-8"
        ) from error
    if not encoded or len(encoded) > MAX_MEMBER_PATH_BYTES:
        raise InventoryError(
            f"{spec.component_id} archive member path has an invalid byte length"
        )
    if "\\" in name or unicodedata.normalize("NFC", name) != name:
        raise InventoryError(
            f"{spec.component_id} archive has a nonportable member path: {name!r}"
        )
    pure = PurePosixPath(name)
    parts = pure.parts
    normalized = pure.as_posix()
    if (
        pure.is_absolute()
        or not parts
        or any(part in {"", ".", ".."} for part in parts)
        or normalized != name.rstrip("/")
        or name.endswith("//")
        or parts[0] != spec.top_level
    ):
        raise InventoryError(
            f"{spec.component_id} archive has an unsafe member path: {name!r}"
        )
    if normalized == spec.top_level:
        return normalized, None
    return normalized, PurePosixPath(*parts[1:]).as_posix()


def inspect_archive(
    data: bytes, spec: SourceSpec
) -> tuple[dict[str, Any], dict[str, bytes]]:
    if len(data) != spec.archive_size_bytes:
        raise InventoryError(
            f"{spec.component_id} source archive size mismatch: expected "
            f"{spec.archive_size_bytes}, got {len(data)}"
        )
    digest = sha256_bytes(data)
    if digest != spec.archive_sha256:
        raise InventoryError(
            f"{spec.component_id} source archive hash mismatch: expected "
            f"{spec.archive_sha256}, got {digest}"
        )

    member_count = 0
    regular_count = 0
    directory_count = 0
    expanded_bytes = 0
    selected_bytes = 0
    root_seen = False
    seen: set[str] = set()
    selected: list[dict[str, Any]] = []
    payloads: dict[str, bytes] = {}
    index_hasher = hashlib.sha256()

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r|*") as bundle:
            for member in bundle:
                member_count += 1
                if member_count > MAX_ARCHIVE_MEMBERS:
                    raise InventoryError(
                        f"{spec.component_id} archive exceeds its member-count limit"
                    )
                normalized, relative = _canonical_member_path(member.name, spec)
                if normalized in seen:
                    raise InventoryError(
                        f"{spec.component_id} archive has duplicate path: "
                        f"{member.name!r}"
                    )
                seen.add(normalized)
                if member.issparse():
                    raise InventoryError(
                        f"{spec.component_id} archive contains a sparse member: "
                        f"{member.name!r}"
                    )
                if member.isdir():
                    if member.size != 0:
                        raise InventoryError(
                            f"{spec.component_id} archive directory has nonzero size"
                        )
                    member_type = "directory"
                    directory_count += 1
                    if normalized == spec.top_level:
                        root_seen = True
                elif member.isfile():
                    if normalized == spec.top_level:
                        raise InventoryError(
                            f"{spec.component_id} top-level source root is not a "
                            "directory"
                        )
                    if member.size < 0 or member.size > MAX_REGULAR_MEMBER_BYTES:
                        raise InventoryError(
                            f"{spec.component_id} archive member exceeds its byte "
                            "limit: "
                            f"{member.name!r}"
                        )
                    member_type = "regular"
                    regular_count += 1
                    expanded_bytes += member.size
                    if expanded_bytes > MAX_EXPANDED_BYTES:
                        raise InventoryError(
                            f"{spec.component_id} archive exceeds its expanded-byte "
                            "limit"
                        )
                else:
                    raise InventoryError(
                        f"{spec.component_id} archive has unsupported member type: "
                        f"{member.name!r}"
                    )

                index_hasher.update(
                    canonical_json_bytes(
                        {
                            "mode": member.mode,
                            "path": normalized,
                            "size_bytes": member.size,
                            "type": member_type,
                        },
                        newline=True,
                    )
                )

                classification = (
                    classify_notice_path(relative)
                    if member_type == "regular" and relative is not None
                    else None
                )
                if classification is None:
                    continue
                if member.size > MAX_SELECTED_MEMBER_BYTES:
                    raise InventoryError(
                        f"{spec.component_id} selected legal member exceeds its byte "
                        f"limit: {member.name!r}"
                    )
                selected_bytes += member.size
                if selected_bytes > MAX_SELECTED_TOTAL_BYTES:
                    raise InventoryError(
                        f"{spec.component_id} selected legal payloads exceed their "
                        "aggregate byte limit"
                    )
                extracted = bundle.extractfile(member)
                if extracted is None:
                    raise InventoryError(
                        f"cannot read selected {spec.component_id} member: "
                        f"{member.name!r}"
                    )
                payload = extracted.read(member.size + 1)
                if len(payload) != member.size:
                    raise InventoryError(
                        f"selected {spec.component_id} member size changed while read: "
                        f"{member.name!r}"
                    )
                payload_digest = sha256_bytes(payload)
                previous = payloads.setdefault(payload_digest, payload)
                if previous != payload:
                    raise InventoryError(
                        "SHA-256 collision between selected source members"
                    )
                selected.append(
                    {
                        "archive_member_path": normalized,
                        "source_relative_path": relative,
                        "classification": classification,
                        "payload": {
                            "path": (
                                f"payloads/sha256/{payload_digest[:2]}/"
                                f"{payload_digest}.source-member"
                            ),
                            "sha256": payload_digest,
                            "size_bytes": len(payload),
                        },
                    }
                )
    except InventoryError:
        raise
    except (EOFError, OSError, tarfile.TarError) as error:
        raise InventoryError(
            f"cannot inspect {spec.component_id} source archive: {error}"
        ) from error

    if member_count == 0 or not root_seen:
        raise InventoryError(
            f"{spec.component_id} archive lacks its exact top-level source directory"
        )
    selected.sort(key=lambda item: item["source_relative_path"])
    selected_paths = {item["source_relative_path"] for item in selected}
    missing = sorted(set(spec.required_notice_paths) - selected_paths)
    if missing:
        raise InventoryError(
            f"{spec.component_id} archive lacks required legal source files: {missing}"
        )

    return (
        {
            "source_archive": {
                "sha256": digest,
                "size_bytes": len(data),
            },
            "top_level_source_root": spec.top_level,
            "member_index": {
                "contract": MEMBER_INDEX_CONTRACT,
                "sha256": index_hasher.hexdigest(),
                "member_count": member_count,
                "regular_member_count": regular_count,
                "directory_member_count": directory_count,
                "regular_member_bytes": expanded_bytes,
            },
            "selection": {
                "contract": SELECTION_CONTRACT,
                "selected_member_count": len(selected),
                "selected_member_bytes": selected_bytes,
                "required_paths": list(spec.required_notice_paths),
                "members": selected,
            },
        },
        payloads,
    )


def build_inventory(
    candidate: Mapping[str, Any],
    registry_binding: Mapping[str, Any],
    archive_data: Mapping[str, bytes],
) -> tuple[dict[str, Any], dict[str, bytes]]:
    components_by_id = {
        component["component_id"]: component
        for component in candidate["source_components"]
    }
    component_reports: list[dict[str, Any]] = []
    all_payloads: dict[str, bytes] = {}
    for component_id in sorted(SOURCE_SPECS):
        spec = SOURCE_SPECS[component_id]
        inspected, payloads = inspect_archive(archive_data[component_id], spec)
        source_record = components_by_id[component_id]
        component_reports.append(
            {
                "component_id": component_id,
                "registry_source_component": source_record,
                "registry_source_component_sha256": object_sha256(source_record),
                "archive_root_contract": spec.top_level,
                **inspected,
            }
        )
        for digest, payload in payloads.items():
            previous = all_payloads.setdefault(digest, payload)
            if previous != payload:
                raise InventoryError("SHA-256 collision across selected source members")

    inventory = {
        "schema_version": 1,
        "inventory_id": INVENTORY_ID,
        "diagnostic_only": True,
        "release_runnable": False,
        "promotion_evidence_eligible": False,
        "candidate_promotion_claim": False,
        "human_legal_approval_claim": False,
        "code_license_approval_claim": False,
        "binary_redistribution_approval_claim": False,
        "patent_approval_claim": False,
        "complete_notices_claim": False,
        "sbom_claim": False,
        "network_required": False,
        "selection_contract": {
            "contract": SELECTION_CONTRACT,
            "case_matching": "Unicode casefold on the final path component",
            "selected_filename_stems": [
                "AUTHORS",
                "CONTRIBUTORS",
                "COPYING",
                "COPYRIGHT",
                "LICENSE",
                "NOTICE",
                "PATENT",
                "PATENTS",
            ],
            "selected_exact_filenames": ["README.libaom"],
            "suffixes": ["exact", "dot", "hyphen"],
            "source_header_scan_performed": False,
            "file_contents_interpreted": False,
            "build_relevance_determined": False,
        },
        "bindings": dict(registry_binding),
        "producer": producer_identity(),
        "source_components": component_reports,
        "limitations": [
            "Selection is filename-based and does not scan source-file headers.",
            "Raw payloads are inventoried without legal interpretation.",
            (
                "The inventory does not determine which source files apply to built "
                "binaries."
            ),
            (
                "The inventory is not a complete transitive package-notice set or "
                "SBOM."
            ),
            (
                "A named human must separately review code licenses, redistribution, "
                "patents, and notices."
            ),
            (
                "The Python runtime, operating system, and kernel are not "
                "transitively content-addressed."
            ),
            "No claim is made about network activity outside this producer process.",
        ],
    }
    return inventory, all_payloads


def _prepare_output_root(raw_path: str) -> Path:
    path = _lexically_normal_absolute(raw_path, "output root")
    if path == Path(path.anchor):
        raise InventoryError("output root must not be a filesystem root")
    _reject_symlink_components(path, "output root", leaf_may_be_missing=True)
    if path.exists() or path.is_symlink():
        raise InventoryError("output root must be a new path")
    try:
        parent = path.parent.resolve(strict=True)
        repository = REPOSITORY_ROOT.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InventoryError(f"cannot resolve output-root parent: {error}") from error
    if _is_within(parent, repository) or _is_within(repository, path):
        raise InventoryError("output root must be outside the repository")
    try:
        os.mkdir(path, 0o700)
    except OSError as error:
        raise InventoryError(f"cannot create output root: {error}") from error
    return path


def _write_exclusive(path: Path, data: bytes, *, mode: int) -> None:
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    descriptor = -1
    try:
        descriptor = os.open(path, flags, mode)
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("write returned no progress")
            view = view[written:]
        os.fsync(descriptor)
        os.fchmod(descriptor, mode)
    except OSError as error:
        raise InventoryError(f"cannot write {path.name}: {error}") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _fsync_directory(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise InventoryError(
            f"cannot open output directory for sync: {error}"
        ) from error
    try:
        os.fsync(descriptor)
    except OSError as error:
        raise InventoryError(f"cannot sync output directory: {error}") from error
    finally:
        os.close(descriptor)


def write_inventory(
    raw_output_root: str,
    inventory: Mapping[str, Any],
    payloads: Mapping[str, bytes],
) -> dict[str, Any]:
    output_root = _prepare_output_root(raw_output_root)
    payload_root = output_root / "payloads" / "sha256"
    try:
        payload_root.mkdir(parents=True, mode=0o700)
    except OSError as error:
        raise InventoryError(f"cannot create payload directory: {error}") from error
    for digest in sorted(payloads):
        payload = payloads[digest]
        if sha256_bytes(payload) != digest:
            raise InventoryError("selected payload identity changed before write")
        bucket = payload_root / digest[:2]
        if not bucket.exists():
            try:
                bucket.mkdir(mode=0o700)
            except OSError as error:
                raise InventoryError(
                    f"cannot create payload bucket: {error}"
                ) from error
        path = bucket / f"{digest}.source-member"
        _write_exclusive(path, payload, mode=0o400)
        _fsync_directory(bucket)

    inventory_data = canonical_json_bytes(inventory, newline=True)
    inventory_digest = sha256_bytes(inventory_data)
    filename = f"source-legal-inventory.{inventory_digest}.json"
    temporary = output_root / f".{filename}.tmp"
    final_path = output_root / filename
    _write_exclusive(temporary, inventory_data, mode=0o400)
    try:
        os.replace(temporary, final_path)
    except OSError as error:
        raise InventoryError(f"cannot publish inventory atomically: {error}") from error
    _fsync_directory(output_root)
    return {
        "inventory_path": str(final_path),
        "sha256": inventory_digest,
        "size_bytes": len(inventory_data),
        "payload_count": len(payloads),
        "diagnostic_only": True,
        "promotion_evidence_eligible": False,
    }


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--libavif-archive", required=True)
    parser.add_argument("--dav1d-archive", required=True)
    parser.add_argument("--libaom-archive", required=True)
    parser.add_argument("--output-root", required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        candidate, registry_binding = load_registry_binding()
        archive_paths = {
            "libavif": arguments.libavif_archive,
            "dav1d": arguments.dav1d_archive,
            "libaom": arguments.libaom_archive,
        }
        archive_data = {
            component_id: read_archive(archive_paths[component_id], spec)
            for component_id, spec in SOURCE_SPECS.items()
        }
        inventory, payloads = build_inventory(
            candidate, registry_binding, archive_data
        )
        result = write_inventory(arguments.output_root, inventory, payloads)
    except InventoryError as error:
        print(f"source legal inventory failed: {error}", file=sys.stderr)
        return 1
    print(canonical_json_bytes(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
