#!/usr/bin/env python3
"""Shared fail-closed primitives for codec qualification contract v2.

This module is qualification-only.  It parses and verifies immutable evidence;
it never executes a codec, a receipt producer, or a candidate runner.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Iterator

MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_RESULT_BYTES = 1024 * 1024 * 1024
MAX_CASES = 5_000
MAX_PIXELS = 150_000_000
MAX_JSON_DEPTH = 256
MAX_JSON_NODES = 1_000_000
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CANONICAL_HASH_CONTRACT = "bgd-contract-value-canonical-json-sha256-v1"

ID = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REVISION = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
TIMESTAMP = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{3})?Z$"
)


class CodecV2Error(RuntimeError):
    """Raised when a v2 contract or bound artifact fails closed."""


def reject_constant(value: str) -> None:
    raise CodecV2Error(f"document contains invalid JSON number {value}")


def reject_float(value: str) -> None:
    raise CodecV2Error(f"document must not contain floating-point number {value}")


def object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CodecV2Error(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def validate_json_value(value: Any, label: str) -> None:
    stack: list[tuple[Any, int, bool]] = [(value, 0, False)]
    nodes = 0
    active_containers: set[int] = set()
    while stack:
        current, depth, exiting = stack.pop()
        if exiting:
            active_containers.remove(id(current))
            continue
        nodes += 1
        if nodes > MAX_JSON_NODES:
            raise CodecV2Error(f"{label} exceeds the JSON node limit")
        if depth > MAX_JSON_DEPTH:
            raise CodecV2Error(f"{label} exceeds the JSON nesting-depth limit")
        if current is None or isinstance(current, bool):
            continue
        if isinstance(current, int):
            if current.bit_length() > 128:
                raise CodecV2Error(f"{label} contains an oversized JSON integer")
            continue
        if isinstance(current, float):
            raise CodecV2Error(f"{label} must not contain floating-point values")
        if isinstance(current, str):
            if any(0xD800 <= ord(character) <= 0xDFFF for character in current):
                raise CodecV2Error(f"{label} contains a Unicode surrogate code point")
            continue
        if isinstance(current, (list, dict)):
            identity = id(current)
            if identity in active_containers:
                raise CodecV2Error(f"{label} contains a cyclic container")
            active_containers.add(identity)
            stack.append((current, depth, True))
            items = current if isinstance(current, list) else current.items()
            if isinstance(current, dict):
                for key, item in items:
                    if not isinstance(key, str):
                        raise CodecV2Error(f"{label} contains a non-string object key")
                    stack.append((key, depth + 1, False))
                    stack.append((item, depth + 1, False))
            else:
                for item in items:
                    stack.append((item, depth + 1, False))
            continue
        raise CodecV2Error(f"{label} contains a non-JSON value")


def decode_json(data: bytes, label: str) -> Any:
    if not 1 <= len(data) <= MAX_JSON_BYTES:
        raise CodecV2Error(f"{label} has an invalid byte size")
    try:
        decoded = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=object_without_duplicates,
            parse_constant=reject_constant,
            parse_float=reject_float,
        )
        validate_json_value(decoded, label)
        return decoded
    except UnicodeDecodeError as error:
        raise CodecV2Error(f"{label} is not UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise CodecV2Error(f"cannot parse {label}: {error}") from error
    except ValueError as error:
        raise CodecV2Error(f"cannot parse {label}: {error}") from error
    except RecursionError as error:
        raise CodecV2Error(f"cannot parse {label}: JSON nesting is too deep") from error


def exact_object(value: Any, fields: set[str] | frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CodecV2Error(f"{label} must be an object")
    expected = set(fields)
    missing = sorted(expected.difference(value))
    extra = sorted(set(value).difference(expected))
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {missing}")
        if extra:
            details.append(f"unexpected {extra}")
        raise CodecV2Error(f"{label} has invalid fields: {', '.join(details)}")
    return value


def text(value: Any, label: str, *, minimum: int = 1, maximum: int = 4096) -> str:
    if (
        not isinstance(value, str)
        or not minimum <= len(value) <= maximum
        or value != value.strip()
        or any(ord(character) < 32 for character in value)
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise CodecV2Error(
            f"{label} must contain {minimum}..={maximum} printable characters without surrounding whitespace"
        )
    return value


def identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) > 128 or not ID.fullmatch(value):
        raise CodecV2Error(
            f"{label} must be a lowercase ASCII identifier of at most 128 characters"
        )
    return value


def digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise CodecV2Error(f"{label} must be a lowercase SHA-256")
    return value


def revision(value: Any, label: str) -> str:
    if not isinstance(value, str) or not REVISION.fullmatch(value):
        raise CodecV2Error(f"{label} must be a 40- or 64-character lowercase revision")
    return value


def integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or not minimum <= value <= maximum
    ):
        raise CodecV2Error(f"{label} must be an integer in {minimum}..={maximum}")
    return value


def boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise CodecV2Error(f"{label} must be boolean")
    return value


def relative_path(value: Any, label: str) -> str:
    result = text(value, label, maximum=1024)
    if "\\" in result or ":" in result or "\x00" in result:
        raise CodecV2Error(f"{label} contains an unsafe path character")
    parts = result.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise CodecV2Error(f"{label} contains an unsafe path component")
    if PurePosixPath(result).is_absolute():
        raise CodecV2Error(f"{label} must be relative")
    return result


def sorted_ids(value: Any, label: str, *, minimum: int = 0, maximum: int = MAX_CASES) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise CodecV2Error(f"{label} must contain {minimum}..={maximum} items")
    result = [identifier(item, f"{label}[{index}]") for index, item in enumerate(value)]
    if result != sorted(set(result)):
        raise CodecV2Error(f"{label} must be sorted and unique")
    return result


def canonical_bytes(value: Any) -> bytes:
    validate_json_value(value, "canonical value")
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError) as error:
        raise CodecV2Error(f"cannot encode canonical value: {error}") from error


def canonical_digest(contract: str, value: Any) -> str:
    return hashlib.sha256(
        canonical_bytes({"contract": contract, "value": value})
    ).hexdigest()


def self_digest(contract: str, value: dict[str, Any], hash_field: str) -> str:
    payload = dict(value)
    payload.pop(hash_field, None)
    return canonical_digest(contract, payload)


def parse_timestamp(value: Any, label: str) -> datetime:
    result = text(value, label, maximum=32)
    if not TIMESTAMP.fullmatch(result):
        raise CodecV2Error(
            f"{label} must be an RFC 3339 UTC timestamp with zero or three fractional digits"
        )
    try:
        parsed = datetime.fromisoformat(result[:-1] + "+00:00")
    except ValueError as error:
        raise CodecV2Error(f"{label} is not a real timestamp") from error
    if parsed.tzinfo != timezone.utc:
        raise CodecV2Error(f"{label} must use UTC")
    return parsed


def validate_timing(value: Any, label: str, *, maximum_ms: int) -> dict[str, Any]:
    timing = exact_object(
        value,
        {"started_at_utc", "finished_at_utc", "duration_milliseconds"},
        label,
    )
    started = parse_timestamp(timing["started_at_utc"], f"{label}.started_at_utc")
    finished = parse_timestamp(timing["finished_at_utc"], f"{label}.finished_at_utc")
    if finished < started:
        raise CodecV2Error(f"{label}.finished_at_utc precedes started_at_utc")
    duration = integer(
        timing["duration_milliseconds"],
        f"{label}.duration_milliseconds",
        0,
        maximum_ms,
    )
    delta = finished - started
    observed = (
        delta.days * 86_400_000
        + delta.seconds * 1_000
        + delta.microseconds // 1_000
    )
    if duration != observed:
        raise CodecV2Error(f"{label}.duration_milliseconds disagrees with timestamps")
    return timing


def is_contained(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def resolve_root(root: Path, label: str, *, repository_disjoint: bool = True) -> Path:
    if not root.is_absolute():
        raise CodecV2Error(f"{label} must be absolute")
    normalized = Path(os.path.normpath(os.fspath(root)))
    if root != normalized or ".." in root.parts:
        raise CodecV2Error(f"{label} must be lexically canonical")
    if repository_disjoint:
        repository = REPOSITORY_ROOT.resolve(strict=True)
        if is_contained(root, repository) or is_contained(repository, root):
            raise CodecV2Error(f"{label} must be disjoint from the repository")
    return root


def _stable_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _directory_identity(metadata: os.stat_result) -> tuple[int, int, int]:
    return (metadata.st_dev, metadata.st_ino, stat.S_IFMT(metadata.st_mode))


class AnchoredRoot:
    """Linux directory-descriptor anchor for all v2 bundle reads.

    Contract v2 is intentionally unavailable on consumers that lack this exact
    primitive.  The producer target recorded by a descriptor is independent of
    the validator host; a Windows/macOS evidence bundle may be consumed on a
    Linux validation host until equivalent native readers are reviewed.
    """

    def __init__(self, path: Path, label: str, *, repository_disjoint: bool = True) -> None:
        if sys.platform != "linux":
            raise CodecV2Error(
                "codec qualification v2 anchored reading is implemented only on Linux"
            )
        self.path = resolve_root(path, label, repository_disjoint=repository_disjoint)
        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        expected_chain: list[tuple[str, tuple[int, int, int]]] = []
        try:
            current_path = Path("/")
            root_metadata = os.lstat(current_path)
            expected_chain.append(("/", _directory_identity(root_metadata)))
            for part in self.path.parts[1:]:
                current_path /= part
                metadata = os.lstat(current_path)
                if not stat.S_ISDIR(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode):
                    raise CodecV2Error(f"{label} contains a non-directory or symlink component")
                expected_chain.append((part, _directory_identity(metadata)))
            current = os.open("/", flags)
            if _directory_identity(os.fstat(current)) != expected_chain[0][1]:
                raise CodecV2Error(f"{label} root directory changed while its anchor was opened")
            for (part, expected_identity) in expected_chain[1:]:
                next_descriptor = os.open(part, flags, dir_fd=current)
                os.close(current)
                current = next_descriptor
                if _directory_identity(os.fstat(current)) != expected_identity:
                    raise CodecV2Error(
                        f"{label} component {part!r} changed while its anchor was opened"
                    )
            self._descriptor = current
            opened = os.fstat(self._descriptor)
        except (OSError, RuntimeError, CodecV2Error) as error:
            if "current" in locals() and current >= 0:
                os.close(current)
            if isinstance(error, CodecV2Error):
                raise
            raise CodecV2Error(f"cannot anchor {label}: {error}") from error
        self._identity = _directory_identity(opened)
        self._label = label

    def close(self) -> None:
        descriptor = getattr(self, "_descriptor", -1)
        if descriptor >= 0:
            os.close(descriptor)
            self._descriptor = -1

    def __del__(self) -> None:
        self.close()

    def file(self, relative: str) -> "AnchoredFile":
        return AnchoredFile(self, relative)

    def subroot(self, relative: str, label: str) -> "AnchoredRoot":
        safe = relative_path(relative, label)
        current = os.dup(self._descriptor)
        flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            for part in PurePosixPath(safe).parts:
                next_descriptor = os.open(part, flags, dir_fd=current)
                os.close(current)
                current = next_descriptor
            opened = os.fstat(current)
        except OSError as error:
            os.close(current)
            raise CodecV2Error(f"cannot anchor {label}: {error}") from error
        expected = self.path.joinpath(*PurePosixPath(safe).parts)
        if not stat.S_ISDIR(opened.st_mode):
            os.close(current)
            raise CodecV2Error(f"{label} changed while its directory anchor was opened")
        result = object.__new__(AnchoredRoot)
        result.path = expected
        result._descriptor = current
        result._identity = _directory_identity(opened)
        result._label = label
        return result

    def _open_descriptor(self, relative: str, label: str) -> int:
        if self._descriptor < 0:
            raise CodecV2Error(f"{self._label} anchor is closed")
        safe = relative_path(relative, label)
        root_now = os.fstat(self._descriptor)
        if _directory_identity(root_now) != self._identity:
            raise CodecV2Error(f"{self._label} changed after its directory anchor was opened")
        parts = PurePosixPath(safe).parts
        current = os.dup(self._descriptor)
        try:
            directory_flags = (
                os.O_RDONLY
                | os.O_DIRECTORY
                | getattr(os, "O_CLOEXEC", 0)
                | getattr(os, "O_NOFOLLOW", 0)
            )
            for part in parts[:-1]:
                next_descriptor = os.open(part, directory_flags, dir_fd=current)
                os.close(current)
                current = next_descriptor
            file_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(parts[-1], file_flags, dir_fd=current)
        except OSError as error:
            raise CodecV2Error(
                f"cannot open {label} beneath its anchored root without symlinks: {error}"
            ) from error
        finally:
            os.close(current)
        return descriptor

    @contextmanager
    def open_reader(
        self,
        relative: str,
        label: str,
        *,
        maximum: int,
        minimum: int = 1,
        expected_size: int | None = None,
        expected_sha256: str | None = None,
    ) -> Iterator[BinaryIO]:
        descriptor = self._open_descriptor(relative, label)
        handle: BinaryIO | None = None
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode):
                raise CodecV2Error(f"{label} must be a regular file")
            if not minimum <= opened.st_size <= maximum:
                raise CodecV2Error(f"{label} has an invalid byte size")
            if expected_size is not None and opened.st_size != expected_size:
                raise CodecV2Error(
                    f"{label} size mismatch: expected {expected_size}, got {opened.st_size}"
                )
            handle = os.fdopen(descriptor, "rb", closefd=True)
            descriptor = -1
            hasher = hashlib.sha256()
            while chunk := handle.read(1024 * 1024):
                hasher.update(chunk)
            hashed = os.fstat(handle.fileno())
            if _stable_identity(opened) != _stable_identity(hashed):
                raise CodecV2Error(f"{label} changed while its identity was verified")
            actual = hasher.hexdigest()
            if expected_sha256 is not None and actual != expected_sha256:
                raise CodecV2Error(
                    f"{label} hash mismatch: expected {expected_sha256}, got {actual}"
                )
            handle.seek(0)
            yield handle
            consumed = os.fstat(handle.fileno())
            if _stable_identity(hashed) != _stable_identity(consumed):
                raise CodecV2Error(f"{label} changed while its verified handle was consumed")
        finally:
            if handle is not None:
                handle.close()
            elif descriptor >= 0:
                os.close(descriptor)


class AnchoredFile:
    def __init__(self, root: AnchoredRoot, relative: str) -> None:
        self.root = root
        self.relative = relative

    @contextmanager
    def open_reader(
        self,
        label: str,
        *,
        maximum: int,
        minimum: int = 1,
        expected_size: int | None = None,
        expected_sha256: str | None = None,
    ) -> Iterator[BinaryIO]:
        with self.root.open_reader(
            self.relative,
            label,
            maximum=maximum,
            minimum=minimum,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
        ) as handle:
            yield handle

    def read_verified(
        self,
        label: str,
        *,
        maximum: int,
        expected_size: int | None = None,
        expected_sha256: str | None = None,
    ) -> bytes:
        with self.open_reader(
            label,
            maximum=maximum,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
        ) as handle:
            return handle.read()


FILE_BINDING_FIELDS = {"path", "sha256", "size_bytes"}


def preflight_binding_budget(
    values: list[tuple[Any, str, int]],
    *,
    label: str,
    maximum_unique_files: int,
    maximum_total_bytes: int,
) -> None:
    """Bound aggregate declared evidence before any member file is opened."""

    paths: dict[str, tuple[str, int]] = {}
    total = 0
    for value, binding_label, per_file_maximum in values:
        binding = exact_object(value, FILE_BINDING_FIELDS, binding_label)
        relative = relative_path(binding["path"], f"{binding_label}.path")
        identity = (
            digest(binding["sha256"], f"{binding_label}.sha256"),
            integer(
                binding["size_bytes"],
                f"{binding_label}.size_bytes",
                1,
                per_file_maximum,
            ),
        )
        previous = paths.get(relative)
        if previous is not None:
            if previous != identity:
                raise CodecV2Error(f"path {relative!r} has conflicting identities")
            continue
        paths[relative] = identity
        if len(paths) > maximum_unique_files:
            raise CodecV2Error(f"{label} exceeds the aggregate file-count limit")
        total += identity[1]
        if total > maximum_total_bytes:
            raise CodecV2Error(f"{label} exceeds the aggregate byte limit")


def validate_file_binding(
    value: Any,
    label: str,
    root: AnchoredRoot,
    paths: dict[str, tuple[str, int]],
    *,
    maximum: int = MAX_FILE_BYTES,
) -> tuple[dict[str, Any], AnchoredFile]:
    binding = exact_object(value, FILE_BINDING_FIELDS, label)
    relative = relative_path(binding["path"], f"{label}.path")
    expected_digest = digest(binding["sha256"], f"{label}.sha256")
    size = integer(binding["size_bytes"], f"{label}.size_bytes", 1, maximum)
    identity = (expected_digest, size)
    previous = paths.setdefault(relative, identity)
    if previous != identity:
        raise CodecV2Error(f"path {relative!r} has conflicting identities")
    path = root.file(relative)
    with path.open_reader(
            label,
            maximum=maximum,
            minimum=1,
            expected_size=size,
            expected_sha256=expected_digest,
        ):
            pass
    return binding, path


def read_bound_bytes(
    value: Any,
    label: str,
    root: AnchoredRoot,
    paths: dict[str, tuple[str, int]],
    *,
    maximum: int = MAX_FILE_BYTES,
) -> tuple[dict[str, Any], AnchoredFile, bytes]:
    binding = exact_object(value, FILE_BINDING_FIELDS, label)
    relative = relative_path(binding["path"], f"{label}.path")
    expected_digest = digest(binding["sha256"], f"{label}.sha256")
    size = integer(binding["size_bytes"], f"{label}.size_bytes", 1, maximum)
    identity = (expected_digest, size)
    previous = paths.setdefault(relative, identity)
    if previous != identity:
        raise CodecV2Error(f"path {relative!r} has conflicting identities")
    path = root.file(relative)
    data = path.read_verified(
            label,
            maximum=maximum,
            expected_size=size,
            expected_sha256=expected_digest,
        )
    return binding, path, data


PIXEL_FIELDS = {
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


def validate_pixel_facts(
    value: Any,
    label: str,
    *,
    expected_contract: str,
) -> dict[str, Any]:
    facts = exact_object(value, PIXEL_FIELDS, label)
    if facts["pixel_contract"] != expected_contract:
        raise CodecV2Error(f"{label}.pixel_contract is unsupported")
    width = integer(facts["width"], f"{label}.width", 1, 65_535)
    height = integer(facts["height"], f"{label}.height", 1, 65_535)
    pixels = width * height
    if pixels > MAX_PIXELS:
        raise CodecV2Error(f"{label} exceeds the pixel limit")
    digest(facts["rgba_sha256"], f"{label}.rgba_sha256")
    digest(facts["alpha_sha256"], f"{label}.alpha_sha256")
    alpha_min = integer(facts["alpha_min"], f"{label}.alpha_min", 0, 255)
    alpha_max = integer(facts["alpha_max"], f"{label}.alpha_max", 0, 255)
    if alpha_min > alpha_max:
        raise CodecV2Error(f"{label}.alpha_min exceeds alpha_max")
    integer(facts["alpha_level_count"], f"{label}.alpha_level_count", 1, 256)
    counts = [
        integer(facts[key], f"{label}.{key}", 0, pixels)
        for key in (
            "transparent_pixel_count",
            "partial_alpha_pixel_count",
            "opaque_pixel_count",
        )
    ]
    if sum(counts) != pixels:
        raise CodecV2Error(f"{label} alpha population does not sum to dimensions")
    hidden_count = integer(
        facts["hidden_rgb_nonzero_transparent_pixel_count"],
        f"{label}.hidden_rgb_nonzero_transparent_pixel_count",
        0,
        counts[0],
    )
    if counts[0]:
        digest(facts["hidden_rgb_sha256"], f"{label}.hidden_rgb_sha256")
    elif facts["hidden_rgb_sha256"] is not None or hidden_count:
        raise CodecV2Error(f"{label} has hidden-RGB facts without transparent pixels")
    identifier(facts["orientation_contract"], f"{label}.orientation_contract")
    if (
        expected_contract == "source-straight-rgba8-v1"
        and facts["orientation_contract"] != "identity"
    ):
        raise CodecV2Error(f"{label} source orientation must be identity")
    if facts["color_contract"] != "srgb8-v1":
        raise CodecV2Error(f"{label}.color_contract is unsupported")
    if facts["alpha_contract"] != "straight-unassociated-dirty-v1":
        raise CodecV2Error(f"{label}.alpha_contract is unsupported")
    return facts


def verify_raw_pixel_facts(
    rgba_path: AnchoredFile,
    alpha_path: AnchoredFile | None,
    rgba_binding: dict[str, Any],
    alpha_binding: dict[str, Any] | None,
    facts: dict[str, Any],
    label: str,
    *,
    maximum: int,
) -> None:
    pixels = facts["width"] * facts["height"]
    if rgba_binding["size_bytes"] != pixels * 4:
        raise CodecV2Error(f"{label} RGBA size disagrees with dimensions")
    if rgba_binding["sha256"] != facts["rgba_sha256"]:
        raise CodecV2Error(f"{label} RGBA hash disagrees with pixel facts")
    if alpha_binding is not None:
        if alpha_path is None or alpha_binding["size_bytes"] != pixels:
            raise CodecV2Error(f"{label} alpha size disagrees with dimensions")
        if alpha_binding["sha256"] != facts["alpha_sha256"]:
            raise CodecV2Error(f"{label} alpha hash disagrees with pixel facts")

    transparent = partial = opaque = hidden_nonzero = observed_pixels = 0
    levels: set[int] = set()
    alpha_hasher = hashlib.sha256()
    hidden_hasher = hashlib.sha256()
    alpha_context = (
            alpha_path.open_reader(
                f"{label} alpha",
                maximum=maximum,
                minimum=1,
                expected_size=alpha_binding["size_bytes"],
                expected_sha256=alpha_binding["sha256"],
            )
            if alpha_path is not None and alpha_binding is not None
            else None
        )
    with rgba_path.open_reader(
            f"{label} RGBA",
            maximum=maximum,
            minimum=1,
            expected_size=rgba_binding["size_bytes"],
            expected_sha256=rgba_binding["sha256"],
        ) as rgba_file:
        alpha_file = alpha_context.__enter__() if alpha_context is not None else None
        try:
            while chunk := rgba_file.read(1024 * 1024):
                if len(chunk) % 4:
                    raise CodecV2Error(f"{label} RGBA is truncated")
                observed_alpha = chunk[3::4]
                if alpha_file is not None and alpha_file.read(len(observed_alpha)) != observed_alpha:
                    raise CodecV2Error(f"{label} RGBA and alpha planes disagree")
                alpha_hasher.update(observed_alpha)
                observed_pixels += len(observed_alpha)
                for index, alpha_value in enumerate(observed_alpha):
                    levels.add(alpha_value)
                    if alpha_value == 0:
                        transparent += 1
                        rgb = chunk[index * 4 : index * 4 + 3]
                        hidden_hasher.update(rgb)
                        if any(rgb):
                            hidden_nonzero += 1
                    elif alpha_value == 255:
                        opaque += 1
                    else:
                        partial += 1
            if alpha_file is not None and alpha_file.read(1):
                raise CodecV2Error(f"{label} alpha plane has trailing bytes")
        finally:
            if alpha_context is not None:
                alpha_context.__exit__(None, None, None)
    if observed_pixels != pixels:
        raise CodecV2Error(f"{label} pixel count disagrees with dimensions")
    observed = {
        "alpha_sha256": alpha_hasher.hexdigest(),
        "alpha_min": min(levels),
        "alpha_max": max(levels),
        "alpha_level_count": len(levels),
        "transparent_pixel_count": transparent,
        "partial_alpha_pixel_count": partial,
        "opaque_pixel_count": opaque,
        "hidden_rgb_nonzero_transparent_pixel_count": hidden_nonzero,
        "hidden_rgb_sha256": hidden_hasher.hexdigest() if transparent else None,
    }
    for key, actual in observed.items():
        if facts[key] != actual:
            raise CodecV2Error(f"{label} declared {key} does not match raw bytes")


def compare_rgba(
    observed_path: AnchoredFile,
    observed_binding: dict[str, Any],
    observed_facts: dict[str, Any],
    source_path: AnchoredFile,
    source_binding: dict[str, Any],
    source_facts: dict[str, Any],
    label: str,
) -> dict[str, Any]:
    maximum_delta = 0
    absolute_error_sum = 0
    alpha_exact = True
    hidden_exact = True
    observed_bytes = source_bytes = 0
    with observed_path.open_reader(
            f"{label} observed RGBA",
            maximum=MAX_RESULT_BYTES,
            minimum=1,
            expected_size=observed_binding["size_bytes"],
            expected_sha256=observed_binding["sha256"],
        ) as observed_file, source_path.open_reader(
            f"{label} source RGBA",
            maximum=MAX_FILE_BYTES,
            minimum=1,
            expected_size=source_binding["size_bytes"],
            expected_sha256=source_binding["sha256"],
        ) as source_file:
        while observed_chunk := observed_file.read(1024 * 1024):
            if len(observed_chunk) % 4:
                raise CodecV2Error(f"{label} observed RGBA is truncated")
            source_chunk = source_file.read(len(observed_chunk))
            observed_bytes += len(observed_chunk)
            source_bytes += len(source_chunk)
            if len(source_chunk) != len(observed_chunk):
                break
            for offset in range(0, len(observed_chunk), 4):
                observed_alpha = observed_chunk[offset + 3]
                source_alpha = source_chunk[offset + 3]
                if observed_alpha != source_alpha:
                    alpha_exact = False
                if source_alpha == 0 and observed_chunk[offset : offset + 3] != source_chunk[offset : offset + 3]:
                    hidden_exact = False
                for channel in range(3):
                    delta = abs(observed_chunk[offset + channel] - source_chunk[offset + channel])
                    maximum_delta = max(maximum_delta, delta)
                    absolute_error_sum += delta
        while trailing := source_file.read(1024 * 1024):
            source_bytes += len(trailing)
    dimensions_exact = (
        observed_facts["width"] == source_facts["width"]
        and observed_facts["height"] == source_facts["height"]
        and observed_bytes == source_bytes
    )
    return {
        "dimensions_exact": dimensions_exact,
        "alpha_exact": alpha_exact and dimensions_exact,
        "hidden_rgb_exact": hidden_exact and dimensions_exact,
        "max_rgb_channel_delta": maximum_delta,
        "rgb_absolute_error_sum": absolute_error_sum,
    }
