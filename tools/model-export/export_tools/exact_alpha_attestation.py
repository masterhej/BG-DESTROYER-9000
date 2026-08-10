"""Fail-closed registry for independently reviewed exact recomposited alpha.

Registry files contain metadata only. The root corpus manifest content-addresses the
whole registry, and each exact-recomposited case additionally pins the canonical hash
of its one attestation record. Cross-checks against corpus artifacts live in
``corpus.py``; this module owns untrusted-file handling and the closed record shape.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
import urllib.parse
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any


REGISTRY_ID = "bgd-exact-alpha-attestations-v1"
RECORD_HASH_CONTRACT = "bgd-canonical-json-v1"
DEFAULT_REGISTRY_PATH = "exact-alpha-attestations.json"
MAX_REGISTRY_BYTES = 8 * 1024 * 1024
MAX_ATTESTATIONS = 10_000
ALLOWED_SOURCE_ALPHA_METHODS = frozenset(
    {
        "controlled-synthetic-alpha",
        "deterministic-object-id-render",
        "deterministic-vector-coverage",
    }
)

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_REVISION_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SEMVER_PATTERN = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+"
    r"(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?"
    r"(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$"
)
_PLACEHOLDER_PATTERN = re.compile(
    r"\b(?:automated|example|maintainer|pending|placeholder|replace|tbd|todo|unknown)\b",
    re.IGNORECASE,
)
_REGISTRY_KEYS = frozenset(
    {"schema_version", "registry_id", "record_hash_contract", "attestations"}
)
_BINDING_KEYS = frozenset({"id", "path", "sha256", "size_bytes"})
_ATTESTATION_KEYS = frozenset(
    {
        "schema_version",
        "attestation_id",
        "case_id",
        "source_group",
        "foreground_artifact",
        "result_alpha_artifact",
        "source_alpha_derivation",
        "corpus_derivation",
        "source_provenance",
        "review",
    }
)
_FOREGROUND_KEYS = frozenset(
    {
        "artifact_id",
        "source_id",
        "sha256",
        "size_bytes",
        "width",
        "height",
        "mode",
        "exif_orientation",
    }
)
_RESULT_KEYS = frozenset(
    {"artifact_id", "sha256", "size_bytes", "width", "height", "mode"}
)
_SOURCE_DERIVATION_KEYS = frozenset(
    {"method", "output_semantics", "tool", "recipe_sha256"}
)
_TOOL_KEYS = frozenset(
    {"name", "version", "immutable_revision", "artifact_sha256", "source_url"}
)
_CORPUS_DERIVATION_KEYS = frozenset(
    {"method", "compositor_id", "recipe_contract_sha256", "parameters_sha256"}
)
_PROVENANCE_KEYS = frozenset(
    {
        "creator",
        "source_page",
        "immutable_source_revision",
        "provenance_evidence_sha256",
        "license_id",
        "license_spdx",
        "license_evidence_sha256",
        "independence_statement",
    }
)
_REVIEW_KEYS = frozenset(
    {
        "reviewer_name",
        "reviewer_affiliation",
        "reviewer_contact",
        "independent_of_source_creator",
        "review_date",
        "disposition",
        "exactness_basis",
    }
)


class ExactAlphaAttestationError(RuntimeError):
    """Raised for invalid registry identity, structure, or review evidence."""


@dataclass(frozen=True)
class RegistryBinding:
    registry_id: str
    path: str
    sha256: str
    size_bytes: int

    def as_dict(self) -> dict[str, str | int]:
        return {
            "id": self.registry_id,
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }


@dataclass(frozen=True)
class LoadedRegistry:
    binding: RegistryBinding
    attestations: list[dict[str, Any]]


def _reject_json_constant(value: str) -> None:
    raise ExactAlphaAttestationError(
        f"exact-alpha registry contains invalid JSON number {value}"
    )


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ExactAlphaAttestationError(
                f"duplicate exact-alpha registry JSON key: {key!r}"
            )
        value[key] = item
    return value


def _exact_keys(value: dict[str, Any], expected: frozenset[str], label: str) -> None:
    missing = sorted(expected.difference(value))
    unexpected = sorted(set(value).difference(expected))
    if missing or unexpected:
        details: list[str] = []
        if missing:
            details.append(f"missing {missing}")
        if unexpected:
            details.append(f"unexpected {unexpected}")
        raise ExactAlphaAttestationError(
            f"{label} has invalid fields: {', '.join(details)}"
        )


def _identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise ExactAlphaAttestationError(f"{label} must be a lowercase ASCII id")
    return value


def _sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_PATTERN.fullmatch(value):
        raise ExactAlphaAttestationError(
            f"{label} must be a lowercase 64-character SHA-256"
        )
    return value


def _positive_integer(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ExactAlphaAttestationError(f"{label} must be a positive integer")
    return value


def _text(value: Any, label: str, *, minimum: int = 1) -> str:
    if not isinstance(value, str) or len(value.strip()) < minimum:
        raise ExactAlphaAttestationError(
            f"{label} must contain at least {minimum} non-whitespace characters"
        )
    if any(ord(character) < 32 and character not in "\n\t" for character in value):
        raise ExactAlphaAttestationError(f"{label} contains control characters")
    return value.strip()


def _nonplaceholder_text(value: Any, label: str, *, minimum: int) -> str:
    normalized = _text(value, label, minimum=minimum)
    if _PLACEHOLDER_PATTERN.search(normalized):
        raise ExactAlphaAttestationError(f"{label} must not contain placeholder text")
    return normalized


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
        raise ExactAlphaAttestationError(
            f"{label} must be a credential-free HTTPS URL without a fragment"
        )
    return url


def _reviewer_contact(value: Any, label: str) -> str:
    contact = _text(value, label)
    parsed = urllib.parse.urlsplit(contact)
    valid_mailto = (
        parsed.scheme == "mailto"
        and bool(parsed.path)
        and "@" in parsed.path
        and not parsed.query
        and not parsed.fragment
    )
    valid_https = (
        parsed.scheme == "https"
        and bool(parsed.netloc)
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
    )
    if not valid_mailto and not valid_https:
        raise ExactAlphaAttestationError(
            f"{label} must be a mailto address or credential-free HTTPS URL"
        )
    if _PLACEHOLDER_PATTERN.search(contact):
        raise ExactAlphaAttestationError(f"{label} must not be a placeholder")
    return contact


def _relative_path(value: Any, label: str) -> str:
    path = _text(value, label)
    if "\\" in path or "\x00" in path:
        raise ExactAlphaAttestationError(f"{label} contains an unsafe character")
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise ExactAlphaAttestationError(f"{label} contains an unsafe path component")
    parsed = PurePosixPath(path)
    if parsed.is_absolute() or ":" in parsed.parts[0]:
        raise ExactAlphaAttestationError(f"{label} must be a relative path")
    return path


def validate_registry_binding(value: Any) -> RegistryBinding:
    if not isinstance(value, dict):
        raise ExactAlphaAttestationError(
            "exact_alpha_attestation_registry must be an object"
        )
    _exact_keys(value, _BINDING_KEYS, "exact_alpha_attestation_registry")
    registry_id = _identifier(value["id"], "exact_alpha_attestation_registry.id")
    if registry_id != REGISTRY_ID:
        raise ExactAlphaAttestationError(
            f"unsupported exact-alpha registry id: {registry_id!r}"
        )
    path = _relative_path(value["path"], "exact_alpha_attestation_registry.path")
    if path != DEFAULT_REGISTRY_PATH:
        raise ExactAlphaAttestationError(
            f"exact-alpha registry path must be {DEFAULT_REGISTRY_PATH!r}"
        )
    digest = _sha256(value["sha256"], "exact_alpha_attestation_registry.sha256")
    size = _positive_integer(
        value["size_bytes"], "exact_alpha_attestation_registry.size_bytes"
    )
    if size > MAX_REGISTRY_BYTES:
        raise ExactAlphaAttestationError("exact-alpha registry exceeds the byte limit")
    return RegistryBinding(registry_id, path, digest, size)


def canonical_attestation_bytes(attestation: dict[str, Any]) -> bytes:
    """Return the v1 canonical bytes used by per-case record hashes."""

    return json.dumps(
        attestation,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def attestation_sha256(attestation: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_attestation_bytes(attestation)).hexdigest()


def _artifact_identity(value: Any, label: str, *, foreground: bool) -> None:
    if not isinstance(value, dict):
        raise ExactAlphaAttestationError(f"{label} must be an object")
    _exact_keys(value, _FOREGROUND_KEYS if foreground else _RESULT_KEYS, label)
    _identifier(value["artifact_id"], f"{label}.artifact_id")
    if foreground:
        _identifier(value["source_id"], f"{label}.source_id")
    _sha256(value["sha256"], f"{label}.sha256")
    _positive_integer(value["size_bytes"], f"{label}.size_bytes")
    _positive_integer(value["width"], f"{label}.width")
    _positive_integer(value["height"], f"{label}.height")
    expected_mode = "RGBA" if foreground else "L"
    if value["mode"] != expected_mode:
        raise ExactAlphaAttestationError(f"{label}.mode must be {expected_mode}")
    if foreground and (
        not isinstance(value["exif_orientation"], int)
        or isinstance(value["exif_orientation"], bool)
        or value["exif_orientation"] not in range(1, 9)
    ):
        raise ExactAlphaAttestationError(
            f"{label}.exif_orientation must be an integer from 1 through 8"
        )


def validate_attestation_record(attestation: Any) -> dict[str, Any]:
    """Validate one closed attestation record independent of a corpus manifest."""

    if not isinstance(attestation, dict):
        raise ExactAlphaAttestationError("exact-alpha attestation must be an object")
    _exact_keys(attestation, _ATTESTATION_KEYS, "exact-alpha attestation")
    if attestation["schema_version"] != 1:
        raise ExactAlphaAttestationError(
            "exact-alpha attestation schema_version must be 1"
        )
    _identifier(attestation["attestation_id"], "attestation_id")
    _identifier(attestation["case_id"], "case_id")
    _identifier(attestation["source_group"], "source_group")
    _artifact_identity(
        attestation["foreground_artifact"], "foreground_artifact", foreground=True
    )
    _artifact_identity(
        attestation["result_alpha_artifact"],
        "result_alpha_artifact",
        foreground=False,
    )

    source_derivation = attestation["source_alpha_derivation"]
    if not isinstance(source_derivation, dict):
        raise ExactAlphaAttestationError("source_alpha_derivation must be an object")
    _exact_keys(
        source_derivation, _SOURCE_DERIVATION_KEYS, "source_alpha_derivation"
    )
    if source_derivation["method"] not in ALLOWED_SOURCE_ALPHA_METHODS:
        raise ExactAlphaAttestationError(
            "source_alpha_derivation.method must identify an independently exact "
            "synthetic, vector, or object-ID process"
        )
    if (
        source_derivation["output_semantics"]
        != "exact-straight-alpha-object-coverage"
    ):
        raise ExactAlphaAttestationError(
            "source_alpha_derivation.output_semantics is not exact object coverage"
        )
    _sha256(source_derivation["recipe_sha256"], "source_alpha_derivation.recipe_sha256")
    tool = source_derivation["tool"]
    if not isinstance(tool, dict):
        raise ExactAlphaAttestationError("source_alpha_derivation.tool must be an object")
    _exact_keys(tool, _TOOL_KEYS, "source_alpha_derivation.tool")
    _nonplaceholder_text(tool["name"], "source_alpha_derivation.tool.name", minimum=3)
    if not isinstance(tool["version"], str) or not _SEMVER_PATTERN.fullmatch(
        tool["version"]
    ):
        raise ExactAlphaAttestationError(
            "source_alpha_derivation.tool.version must be SemVer"
        )
    if not isinstance(tool["immutable_revision"], str) or not _REVISION_PATTERN.fullmatch(
        tool["immutable_revision"]
    ):
        raise ExactAlphaAttestationError(
            "source_alpha_derivation.tool.immutable_revision must be 40 or 64 hex"
        )
    _sha256(
        tool["artifact_sha256"], "source_alpha_derivation.tool.artifact_sha256"
    )
    _https_url(tool["source_url"], "source_alpha_derivation.tool.source_url")

    corpus_derivation = attestation["corpus_derivation"]
    if not isinstance(corpus_derivation, dict):
        raise ExactAlphaAttestationError("corpus_derivation must be an object")
    _exact_keys(corpus_derivation, _CORPUS_DERIVATION_KEYS, "corpus_derivation")
    if corpus_derivation["method"] != "source-alpha-through-pinned-compositor":
        raise ExactAlphaAttestationError(
            "corpus_derivation.method must use the pinned compositor"
        )
    _identifier(corpus_derivation["compositor_id"], "corpus_derivation.compositor_id")
    _sha256(
        corpus_derivation["recipe_contract_sha256"],
        "corpus_derivation.recipe_contract_sha256",
    )
    _sha256(
        corpus_derivation["parameters_sha256"],
        "corpus_derivation.parameters_sha256",
    )

    provenance = attestation["source_provenance"]
    if not isinstance(provenance, dict):
        raise ExactAlphaAttestationError("source_provenance must be an object")
    _exact_keys(provenance, _PROVENANCE_KEYS, "source_provenance")
    creator = _nonplaceholder_text(
        provenance["creator"], "source_provenance.creator", minimum=3
    )
    _https_url(provenance["source_page"], "source_provenance.source_page")
    revision = provenance["immutable_source_revision"]
    if not isinstance(revision, str) or not _REVISION_PATTERN.fullmatch(revision):
        raise ExactAlphaAttestationError(
            "source_provenance.immutable_source_revision must be 40 or 64 hex"
        )
    _sha256(
        provenance["provenance_evidence_sha256"],
        "source_provenance.provenance_evidence_sha256",
    )
    _identifier(provenance["license_id"], "source_provenance.license_id")
    _nonplaceholder_text(
        provenance["license_spdx"], "source_provenance.license_spdx", minimum=3
    )
    _sha256(
        provenance["license_evidence_sha256"],
        "source_provenance.license_evidence_sha256",
    )
    independence = _nonplaceholder_text(
        provenance["independence_statement"],
        "source_provenance.independence_statement",
        minimum=100,
    )
    if len(independence.split()) < 16:
        raise ExactAlphaAttestationError(
            "source_provenance.independence_statement must be substantive"
        )

    review = attestation["review"]
    if not isinstance(review, dict):
        raise ExactAlphaAttestationError("review must be an object")
    _exact_keys(review, _REVIEW_KEYS, "review")
    reviewer_name = _nonplaceholder_text(
        review["reviewer_name"], "review.reviewer_name", minimum=5
    )
    if len(reviewer_name.split()) < 2:
        raise ExactAlphaAttestationError(
            "review.reviewer_name must name an individual with at least two words"
        )
    _nonplaceholder_text(
        review["reviewer_affiliation"], "review.reviewer_affiliation", minimum=3
    )
    _reviewer_contact(review["reviewer_contact"], "review.reviewer_contact")
    if review["independent_of_source_creator"] is not True:
        raise ExactAlphaAttestationError(
            "review.independent_of_source_creator must be true"
        )
    if reviewer_name.casefold() == creator.casefold():
        raise ExactAlphaAttestationError(
            "exact-alpha reviewer must be independent of the source creator"
        )
    review_date = _text(review["review_date"], "review.review_date")
    try:
        parsed_date = date.fromisoformat(review_date)
    except ValueError as error:
        raise ExactAlphaAttestationError(
            "review.review_date must be a real YYYY-MM-DD date"
        ) from error
    if parsed_date.isoformat() != review_date or parsed_date > date.today():
        raise ExactAlphaAttestationError(
            "review.review_date must be a real nonfuture YYYY-MM-DD date"
        )
    if review["disposition"] != "approved-exact-ground-truth":
        raise ExactAlphaAttestationError(
            "review.disposition must be approved-exact-ground-truth"
        )
    exactness_basis = _nonplaceholder_text(
        review["exactness_basis"], "review.exactness_basis", minimum=180
    )
    if len(exactness_basis.split()) < 28:
        raise ExactAlphaAttestationError(
            "review.exactness_basis must substantively explain exactness"
        )
    return attestation


def decode_registry(data: bytes, *, label: str) -> list[dict[str, Any]]:
    try:
        registry = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except UnicodeDecodeError as error:
        raise ExactAlphaAttestationError(f"cannot decode {label}: {error}") from error
    except json.JSONDecodeError as error:
        raise ExactAlphaAttestationError(f"cannot parse {label}: {error}") from error
    if not isinstance(registry, dict):
        raise ExactAlphaAttestationError("exact-alpha registry must be an object")
    _exact_keys(registry, _REGISTRY_KEYS, "exact-alpha registry")
    if registry["schema_version"] != 1:
        raise ExactAlphaAttestationError("exact-alpha registry schema_version must be 1")
    if registry["registry_id"] != REGISTRY_ID:
        raise ExactAlphaAttestationError("exact-alpha registry_id is unsupported")
    if registry["record_hash_contract"] != RECORD_HASH_CONTRACT:
        raise ExactAlphaAttestationError("exact-alpha record_hash_contract is unsupported")
    attestations = registry["attestations"]
    if not isinstance(attestations, list) or len(attestations) > MAX_ATTESTATIONS:
        raise ExactAlphaAttestationError(
            "exact-alpha attestations must be a bounded array"
        )
    seen_ids: set[str] = set()
    for attestation in attestations:
        validate_attestation_record(attestation)
        identifier = attestation["attestation_id"]
        if identifier.casefold() in seen_ids:
            raise ExactAlphaAttestationError(
                f"duplicate exact-alpha attestation_id: {identifier}"
            )
        seen_ids.add(identifier.casefold())
    return attestations


def load_bound_registry(manifest_directory: Path, binding: Any) -> LoadedRegistry:
    identity = validate_registry_binding(binding)
    root = manifest_directory.resolve()
    candidate = root.joinpath(*PurePosixPath(identity.path).parts)
    current = root
    for part in PurePosixPath(identity.path).parts:
        current /= part
        if current.is_symlink():
            raise ExactAlphaAttestationError(
                f"exact-alpha registry path must not use symlinks: {identity.path}"
            )
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
        metadata = candidate.lstat()
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        raise ExactAlphaAttestationError(
            f"cannot resolve exact-alpha registry {identity.path}: {error}"
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise ExactAlphaAttestationError("exact-alpha registry must be a regular file")
    if metadata.st_size != identity.size_bytes:
        raise ExactAlphaAttestationError(
            f"exact-alpha registry size mismatch: expected {identity.size_bytes}, "
            f"got {metadata.st_size}"
        )
    if metadata.st_size > MAX_REGISTRY_BYTES:
        raise ExactAlphaAttestationError("exact-alpha registry exceeds the byte limit")
    try:
        data = candidate.read_bytes()
    except OSError as error:
        raise ExactAlphaAttestationError(
            f"cannot read exact-alpha registry: {error}"
        ) from error
    digest = hashlib.sha256(data).hexdigest()
    if digest != identity.sha256:
        raise ExactAlphaAttestationError(
            f"exact-alpha registry hash mismatch: expected {identity.sha256}, got {digest}"
        )
    attestations = decode_registry(data, label=f"exact-alpha registry {candidate}")
    return LoadedRegistry(identity, attestations)
