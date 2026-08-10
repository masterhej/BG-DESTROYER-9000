from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from PIL import Image, ImageChops, UnidentifiedImageError

from export_tools.compositor import COMPOSITOR_ID, compose_foreground
from export_tools.exact_alpha_attestation import (
    REGISTRY_ID as EXACT_ALPHA_REGISTRY_ID,
    ExactAlphaAttestationError,
    attestation_sha256,
    load_bound_registry,
    validate_attestation_record,
    validate_registry_binding,
)
from export_tools.generator import GENERATOR_ID, GeneratedArtifact, generate_pair
from export_tools.metric_contract import (
    MetricContractError,
    load_bound_metric_contract,
    validate_metric_contract_binding,
)
from export_tools.orientation import decode_oriented_image


ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
SHA1_PATTERN = re.compile(r"^[0-9a-f]{40}$")
ALLOWED_ROLES = {"input", "alpha", "trimap", "foreground", "background"}
ALLOWED_ORIGINS = {
    "natural-source",
    "generated-procedural",
    "generated-composite",
}
ALLOWED_ASPECTS = {"square", "portrait", "landscape"}
ALLOWED_EVIDENCE_TIERS = {
    "exact-procedural-alpha",
    "exact-recomposited-alpha",
    "published-soft-alpha",
    "published-estimated-alpha",
    "published-binary-mask",
    "qualitative-only",
}
ALLOWED_DISTRIBUTIONS = {"redistributable", "download-only"}
ALLOWED_REVIEW_STATUSES = {"approved", "pending", "rejected"}
MAX_CORPUS_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_CORPUS_SOURCE_BYTES = 1024 * 1024 * 1024
MAX_CORPUS_IMAGE_SIDE = 65_535
MAX_CORPUS_IMAGE_PIXELS = 150_000_000


class CorpusError(RuntimeError):
    """Raised when a golden-corpus invariant fails."""


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise CorpusError(f"duplicate JSON object key: {key!r}")
        value[key] = item
    return value


def _decode_json(text: str, context: str) -> dict[str, Any]:
    try:
        value = json.loads(text, object_pairs_hook=_object_without_duplicate_keys)
    except json.JSONDecodeError as error:
        raise CorpusError(f"cannot parse {context}: {error}") from error
    return _require_dict(value, context)


def _require_known_keys(
    value: dict[str, Any], allowed: set[str], context: str
) -> None:
    unknown = sorted(set(value).difference(allowed))
    if unknown:
        raise CorpusError(f"{context} has unknown fields: {unknown}")


@dataclass(frozen=True)
class MaterializationSummary:
    generated_cases: int
    composited_cases: int
    downloaded_sources: int
    verified_artifacts: int

    def as_dict(self) -> dict[str, int]:
        return {
            "generated_cases": self.generated_cases,
            "composited_cases": self.composited_cases,
            "downloaded_sources": self.downloaded_sources,
            "verified_artifacts": self.verified_artifacts,
        }


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _read_verified_artifact_file(
    path: Path, artifact: dict[str, Any], context: str
) -> bytes:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise CorpusError(f"cannot stat {context}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise CorpusError(f"{context} must be a regular file")
    if metadata.st_size != artifact["size_bytes"]:
        raise CorpusError(f"{context} byte size differs from its manifest")
    if metadata.st_size > MAX_CORPUS_ARTIFACT_BYTES:
        raise CorpusError(f"{context} exceeds the artifact byte limit")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise CorpusError(f"cannot read {context}: {error}") from error
    if sha256_bytes(data) != artifact["sha256"]:
        raise CorpusError(f"{context} SHA-256 differs from its manifest")
    return data


def _require_dict(value: Any, context: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CorpusError(f"{context} must be an object")
    return value


def _require_list(value: Any, context: str) -> list[Any]:
    if not isinstance(value, list):
        raise CorpusError(f"{context} must be an array")
    return value


def _require_text(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CorpusError(f"{context} must be a non-empty string")
    return value


def _validate_id(value: Any, context: str) -> str:
    identifier = _require_text(value, context)
    if not ID_PATTERN.fullmatch(identifier):
        raise CorpusError(f"{context} must be lowercase ASCII with no spaces: {identifier!r}")
    return identifier


def _validate_sha256(value: Any, context: str) -> str:
    sha256 = _require_text(value, context)
    if not SHA256_PATTERN.fullmatch(sha256):
        raise CorpusError(f"{context} must be a lowercase 64-character SHA-256")
    return sha256


def _validate_size(value: Any, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise CorpusError(f"{context} must be a positive integer")
    return value


def _validate_non_negative_integer(value: Any, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise CorpusError(f"{context} must be a non-negative integer")
    return value


def _validate_https_url(value: Any, context: str) -> str:
    url = _require_text(value, context)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise CorpusError(f"{context} must be an absolute HTTPS URL")
    if parsed.username is not None or parsed.password is not None:
        raise CorpusError(f"{context} must not contain credentials")
    if parsed.fragment:
        raise CorpusError(f"{context} must not contain a fragment")
    return url


def _validate_relative_path(value: Any, context: str) -> str:
    raw = _require_text(value, context)
    if "\\" in raw:
        raise CorpusError(f"{context} must use forward slashes")
    if any(part in {"", ".", ".."} for part in raw.split("/")):
        raise CorpusError(f"{context} contains an unsafe path component")
    path = PurePosixPath(raw)
    if path.is_absolute() or raw.startswith("/"):
        raise CorpusError(f"{context} must be relative")
    if any(part in {"", ".", ".."} for part in path.parts):
        raise CorpusError(f"{context} contains an unsafe path component")
    if ":" in path.parts[0]:
        raise CorpusError(f"{context} must not use a drive-qualified path")
    return raw


def _unique_table(rows: list[Any], table_name: str) -> dict[str, dict[str, Any]]:
    table: dict[str, dict[str, Any]] = {}
    casefolded: set[str] = set()
    for index, value in enumerate(rows):
        row = _require_dict(value, f"{table_name}[{index}]")
        identifier = _validate_id(row.get("id"), f"{table_name}[{index}].id")
        if identifier in table or identifier.casefold() in casefolded:
            raise CorpusError(f"duplicate {table_name} id: {identifier}")
        table[identifier] = row
        casefolded.add(identifier.casefold())
    return table


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = _decode_json(
            path.read_text(encoding="utf-8"), f"corpus manifest {path}"
        )
    except (OSError, UnicodeError) as error:
        raise CorpusError(f"cannot read corpus manifest {path}: {error}") from error

    manifest_directory = path.parent.resolve()
    try:
        metric_contract = load_bound_metric_contract(
            manifest_directory, manifest.get("metric_contract")
        )
    except MetricContractError as error:
        raise CorpusError(f"invalid metric contract: {error}") from error
    manifest["metric_contract"] = metric_contract.as_dict()

    root_attestations = manifest.get("exact_alpha_attestations")
    if root_attestations != []:
        raise CorpusError(
            "root exact_alpha_attestations must be empty; records belong in the "
            "content-addressed registry"
        )
    try:
        exact_alpha_registry = load_bound_registry(
            manifest_directory,
            manifest.get("exact_alpha_attestation_registry"),
        )
    except ExactAlphaAttestationError as error:
        raise CorpusError(f"invalid exact-alpha attestation registry: {error}") from error
    manifest["exact_alpha_attestation_registry"] = (
        exact_alpha_registry.binding.as_dict()
    )
    manifest["exact_alpha_attestations"].extend(
        exact_alpha_registry.attestations
    )

    # Large, independently reviewed source families live in content-addressed
    # catalog fragments. The loaded representation remains one normalized
    # manifest, while reviewers can work on a bounded catalog without touching
    # unrelated generated fixtures.
    catalog_entries = manifest.get("catalogs", [])
    if not isinstance(catalog_entries, list):
        raise CorpusError("catalogs must be an array")
    seen_catalog_paths: set[str] = set()
    for index, value in enumerate(catalog_entries):
        entry = _require_dict(value, f"catalogs[{index}]")
        relative_path = _validate_relative_path(
            entry.get("path"), f"catalogs[{index}].path"
        )
        folded_path = relative_path.casefold()
        if folded_path in seen_catalog_paths:
            raise CorpusError(f"duplicate case-folded catalog path: {relative_path}")
        seen_catalog_paths.add(folded_path)
        expected_sha256 = _validate_sha256(
            entry.get("sha256"), f"catalogs[{index}].sha256"
        )
        declared_catalog_path = manifest_directory / relative_path
        current = manifest_directory
        for part in PurePosixPath(relative_path).parts:
            current /= part
            if current.is_symlink():
                raise CorpusError(f"catalog path must not use symlinks: {relative_path}")
        catalog_path = declared_catalog_path.resolve()
        if not catalog_path.is_relative_to(manifest_directory):
            raise CorpusError(f"catalog path escapes manifest directory: {relative_path}")
        try:
            actual_sha256, _ = sha256_file(catalog_path)
        except OSError as error:
            raise CorpusError(f"cannot read corpus catalog {catalog_path}: {error}") from error
        if actual_sha256 != expected_sha256:
            raise CorpusError(
                f"catalog hash mismatch for {relative_path}: "
                f"expected {expected_sha256}, got {actual_sha256}"
            )
        try:
            catalog = _decode_json(
                catalog_path.read_text(encoding="utf-8"),
                f"corpus catalog {catalog_path}",
            )
        except (OSError, UnicodeError) as error:
            raise CorpusError(f"cannot read corpus catalog {catalog_path}: {error}") from error
        if catalog.get("schema_version") != 1:
            raise CorpusError(f"catalog {relative_path} schema_version must be 1")
        _validate_id(catalog.get("catalog_id"), f"catalog {relative_path}.catalog_id")
        allowed_keys = {
            "schema_version",
            "catalog_id",
            "source_audits",
            "licenses",
            "sources",
            "artifacts",
            "cases",
        }
        unknown_keys = set(catalog).difference(allowed_keys)
        if unknown_keys:
            raise CorpusError(
                f"catalog {relative_path} has unknown keys: {sorted(unknown_keys)}"
            )
        source_audits = catalog.get("source_audits", [])
        if not isinstance(source_audits, list):
            raise CorpusError(f"catalog {relative_path}.source_audits must be an array")
        audit_ids: set[str] = set()
        for audit_index, audit_value in enumerate(source_audits):
            audit = _require_dict(
                audit_value,
                f"catalog {relative_path}.source_audits[{audit_index}]",
            )
            _require_known_keys(
                audit,
                {"audit_id", "sha256", "source_count"},
                f"catalog {relative_path}.source_audits[{audit_index}]",
            )
            audit_id = _validate_id(
                audit.get("audit_id"),
                f"catalog {relative_path}.source_audits[{audit_index}].audit_id",
            )
            if audit_id in audit_ids:
                raise CorpusError(
                    f"catalog {relative_path} has duplicate source audit {audit_id}"
                )
            audit_ids.add(audit_id)
            _validate_sha256(
                audit.get("sha256"),
                f"catalog {relative_path}.source_audits[{audit_index}].sha256",
            )
            _validate_size(
                audit.get("source_count"),
                f"catalog {relative_path}.source_audits[{audit_index}].source_count",
            )
        for table_name in ("licenses", "sources", "artifacts", "cases"):
            rows = _require_list(
                catalog.get(table_name), f"catalog {relative_path}.{table_name}"
            )
            base_rows = _require_list(manifest.get(table_name), table_name)
            base_rows.extend(rows)
    validate_manifest(manifest)
    return manifest


def _canonical_parameters_sha256(parameters: dict[str, Any]) -> str:
    try:
        encoded = json.dumps(
            parameters,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise CorpusError(
            f"composition parameters are not canonical JSON: {error}"
        ) from error
    return sha256_bytes(encoded)


def _validate_exact_recomposited_attestation(
    case_id: str,
    case: dict[str, Any],
    binding_value: Any,
    attestations: dict[str, dict[str, Any]],
    artifacts: dict[str, dict[str, Any]],
    sources: dict[str, dict[str, Any]],
    licenses: dict[str, dict[str, Any]],
) -> None:
    """Bind independently reviewed source alpha to one exact composite case."""

    if not isinstance(binding_value, dict):
        raise CorpusError(
            f"case {case_id} exact recomposited evidence requires a "
            "ground-truth attestation object"
        )
    _require_known_keys(
        binding_value,
        {"registry_id", "attestation_id", "sha256"},
        f"case {case_id}.ground_truth_attestation",
    )
    if binding_value.get("registry_id") != EXACT_ALPHA_REGISTRY_ID:
        raise CorpusError(
            f"case {case_id} ground-truth attestation uses an unsupported registry"
        )
    attestation_id = _validate_id(
        binding_value.get("attestation_id"),
        f"case {case_id}.ground_truth_attestation.attestation_id",
    )
    expected_hash = _validate_sha256(
        binding_value.get("sha256"),
        f"case {case_id}.ground_truth_attestation.sha256",
    )
    attestation = attestations.get(attestation_id)
    if attestation is None:
        raise CorpusError(
            f"case {case_id} references missing exact-alpha attestation {attestation_id}"
        )
    actual_hash = attestation_sha256(attestation)
    if actual_hash != expected_hash:
        raise CorpusError(
            f"case {case_id} exact-alpha attestation record hash mismatch"
        )
    if attestation["case_id"] != case_id:
        raise CorpusError(
            f"case {case_id} cannot reuse attestation for case "
            f"{attestation['case_id']}"
        )
    if attestation["source_group"] != case["source_group"]:
        raise CorpusError(
            f"case {case_id} attestation source_group does not match"
        )
    composition = case.get("composition")
    if not isinstance(composition, dict):
        raise CorpusError(
            f"case {case_id} exact recomposited evidence requires composition"
        )
    foreground = artifacts[composition["foreground"]]
    expected_foreground = {
        "artifact_id": foreground["id"],
        "source_id": foreground["source"],
        "sha256": foreground["sha256"],
        "size_bytes": foreground["size_bytes"],
        "width": foreground["width"],
        "height": foreground["height"],
        "mode": foreground["mode"],
        "exif_orientation": foreground["exif_orientation"],
    }
    if attestation["foreground_artifact"] != expected_foreground:
        raise CorpusError(
            f"case {case_id} attestation foreground identity does not match the manifest"
        )
    if foreground["mode"] != "RGBA":
        raise CorpusError(
            f"case {case_id} exact recomposition requires a straight RGBA foreground"
        )
    alpha = artifacts[case["alpha"]]
    expected_result = {
        "artifact_id": alpha["id"],
        "sha256": alpha["sha256"],
        "size_bytes": alpha["size_bytes"],
        "width": alpha["width"],
        "height": alpha["height"],
        "mode": alpha["mode"],
    }
    if attestation["result_alpha_artifact"] != expected_result:
        raise CorpusError(
            f"case {case_id} attestation result alpha identity does not match"
        )

    composite_source = sources[alpha["source"]]
    corpus_derivation = attestation["corpus_derivation"]
    if corpus_derivation["compositor_id"] != COMPOSITOR_ID:
        raise CorpusError(
            f"case {case_id} attestation compositor_id does not match"
        )
    if (
        corpus_derivation["recipe_contract_sha256"]
        != composite_source["recipe_contract_sha256"]
    ):
        raise CorpusError(
            f"case {case_id} attestation compositor recipe identity does not match"
        )
    parameters_hash = _canonical_parameters_sha256(composition["parameters"])
    if corpus_derivation["parameters_sha256"] != parameters_hash:
        raise CorpusError(
            f"case {case_id} attestation composition parameters do not match"
        )

    foreground_source = sources[foreground["source"]]
    if foreground_source["kind"] == "generated":
        raise CorpusError(
            f"case {case_id} exact-alpha source must be independently sourced"
        )
    provenance = attestation["source_provenance"]
    expected_revision = foreground_source.get(
        "upstream_sha1", foreground_source.get("sha256")
    )
    if provenance["immutable_source_revision"] != expected_revision:
        raise CorpusError(
            f"case {case_id} attestation source revision does not match"
        )
    if provenance["creator"] != foreground["creator"]:
        raise CorpusError(
            f"case {case_id} attestation source creator does not match"
        )
    if provenance["source_page"] != foreground["source_page"]:
        raise CorpusError(
            f"case {case_id} attestation source page does not match"
        )
    license_record = licenses[foreground["license"]]
    if provenance["license_id"] != license_record["id"]:
        raise CorpusError(
            f"case {case_id} attestation license id does not match"
        )
    if provenance["license_spdx"] != license_record["spdx"]:
        raise CorpusError(
            f"case {case_id} attestation SPDX identity does not match"
        )
    if (
        provenance["license_evidence_sha256"]
        != license_record["evidence_sha256"]
    ):
        raise CorpusError(
            f"case {case_id} attestation license evidence does not match"
        )
    if (
        license_record["review_status"] != "approved"
        or license_record["distribution"] != "redistributable"
    ):
        raise CorpusError(
            f"case {case_id} exact-alpha source license requires approved "
            "redistributable review"
        )
    concerns = license_record["provenance_concerns"].casefold()
    disqualifying_terms = (
        "binary mask",
        "estimated",
        "not independently captured ground truth",
        "sign-off pending",
    )
    if any(term in concerns for term in disqualifying_terms):
        raise CorpusError(
            f"case {case_id} source provenance explicitly disqualifies exact alpha"
        )


def validate_manifest(manifest: dict[str, Any]) -> None:
    if not isinstance(manifest, dict):
        raise CorpusError("corpus manifest must be an object")
    _require_known_keys(
        manifest,
        {
            "schema_version",
            "corpus_id",
            "status",
            "metric_protocol",
            "metric_contract",
            "exact_alpha_attestation_registry",
            "exact_alpha_attestations",
            "catalogs",
            "coverage_requirements",
            "quality_gate_requirements",
            "licenses",
            "sources",
            "artifacts",
            "cases",
        },
        "corpus manifest",
    )
    if manifest.get("schema_version") != 1:
        raise CorpusError("corpus manifest schema_version must be 1")
    _validate_id(manifest.get("corpus_id"), "corpus_id")
    metric_protocol = _validate_id(
        manifest.get("metric_protocol"), "metric_protocol"
    )
    try:
        metric_contract = validate_metric_contract_binding(
            manifest.get("metric_contract")
        )
    except MetricContractError as error:
        raise CorpusError(f"invalid metric contract: {error}") from error
    if metric_contract.protocol_id != metric_protocol:
        raise CorpusError(
            "metric_contract.protocol_id must match metric_protocol"
        )
    try:
        validate_registry_binding(
            manifest.get("exact_alpha_attestation_registry")
        )
    except ExactAlphaAttestationError as error:
        raise CorpusError(
            f"invalid exact-alpha attestation registry: {error}"
        ) from error
    if manifest.get("status") not in {"draft", "release-candidate", "frozen"}:
        raise CorpusError("status must be draft, release-candidate, or frozen")
    catalogs = manifest.get("catalogs", [])
    if not isinstance(catalogs, list):
        raise CorpusError("catalogs must be an array")
    catalog_paths: set[str] = set()
    for index, value in enumerate(catalogs):
        entry = _require_dict(value, f"catalogs[{index}]")
        _require_known_keys(entry, {"path", "sha256"}, f"catalogs[{index}]")
        relative_path = _validate_relative_path(
            entry.get("path"), f"catalogs[{index}].path"
        )
        if relative_path.casefold() in catalog_paths:
            raise CorpusError(f"duplicate case-folded catalog path: {relative_path}")
        catalog_paths.add(relative_path.casefold())
        _validate_sha256(entry.get("sha256"), f"catalogs[{index}].sha256")

    requirements = _require_dict(
        manifest.get("coverage_requirements"), "coverage_requirements"
    )
    _require_known_keys(
        requirements,
        {
            "minimum_cases",
            "minimum_natural_source_groups",
            "required_primary_categories",
            "required_exif_orientations",
            "minimum_aspect_counts",
            "minimum_rgba_inputs",
            "minimum_nonopaque_rgba_inputs",
        },
        "coverage_requirements",
    )
    _validate_size(requirements.get("minimum_cases"), "coverage_requirements.minimum_cases")
    _validate_non_negative_integer(
        requirements.get("minimum_natural_source_groups"),
        "coverage_requirements.minimum_natural_source_groups",
    )
    required_categories = _require_dict(
        requirements.get("required_primary_categories"),
        "coverage_requirements.required_primary_categories",
    )
    if not required_categories:
        raise CorpusError("required_primary_categories must not be empty")
    for category, count in required_categories.items():
        _validate_id(category, "required primary category")
        _validate_size(count, f"required category {category}")
    orientations = _require_list(
        requirements.get("required_exif_orientations"),
        "coverage_requirements.required_exif_orientations",
    )
    if (
        not orientations
        or any(
            not isinstance(orientation, int)
            or isinstance(orientation, bool)
            or orientation not in range(1, 9)
            for orientation in orientations
        )
        or len(set(orientations)) != len(orientations)
    ):
        raise CorpusError(
            "required_exif_orientations must contain unique integers from 1 through 8"
        )
    aspect_counts = _require_dict(
        requirements.get("minimum_aspect_counts"),
        "coverage_requirements.minimum_aspect_counts",
    )
    if set(aspect_counts) != ALLOWED_ASPECTS:
        raise CorpusError("minimum_aspect_counts must define square, portrait, and landscape")
    for aspect, count in aspect_counts.items():
        _validate_non_negative_integer(count, f"minimum aspect count {aspect}")
    for name in ("minimum_rgba_inputs", "minimum_nonopaque_rgba_inputs"):
        _validate_non_negative_integer(
            requirements.get(name), f"coverage_requirements.{name}"
        )

    quality_requirements = _require_dict(
        manifest.get("quality_gate_requirements"), "quality_gate_requirements"
    )
    _require_known_keys(
        quality_requirements,
        {
            "required_exact_categories",
            "minimum_exact_recomposited_source_groups",
        },
        "quality_gate_requirements",
    )
    exact_categories = _require_list(
        quality_requirements.get("required_exact_categories"),
        "quality_gate_requirements.required_exact_categories",
    )
    if not exact_categories:
        raise CorpusError("required_exact_categories must not be empty")
    normalized_exact_categories = [
        _validate_id(category, "required exact category")
        for category in exact_categories
    ]
    if len(set(normalized_exact_categories)) != len(normalized_exact_categories):
        raise CorpusError("required_exact_categories must be unique")
    unknown_exact_categories = set(normalized_exact_categories).difference(
        required_categories
    )
    if unknown_exact_categories:
        raise CorpusError(
            "required_exact_categories contains unplanned categories: "
            f"{sorted(unknown_exact_categories)}"
        )
    exact_group_minimum = quality_requirements.get(
        "minimum_exact_recomposited_source_groups"
    )
    if (
        not isinstance(exact_group_minimum, int)
        or isinstance(exact_group_minimum, bool)
        or exact_group_minimum < 0
    ):
        raise CorpusError(
            "minimum_exact_recomposited_source_groups must be a non-negative integer"
        )

    licenses = _unique_table(
        _require_list(manifest.get("licenses"), "licenses"), "licenses"
    )
    sources = _unique_table(
        _require_list(manifest.get("sources"), "sources"), "sources"
    )
    artifacts = _unique_table(
        _require_list(manifest.get("artifacts"), "artifacts"), "artifacts"
    )
    cases = _unique_table(_require_list(manifest.get("cases"), "cases"), "cases")
    attestation_rows = _require_list(
        manifest.get("exact_alpha_attestations"), "exact_alpha_attestations"
    )
    attestations: dict[str, dict[str, Any]] = {}
    attestation_ids_casefolded: set[str] = set()
    for index, value in enumerate(attestation_rows):
        try:
            attestation = validate_attestation_record(value)
        except ExactAlphaAttestationError as error:
            raise CorpusError(
                f"invalid exact-alpha attestation[{index}]: {error}"
            ) from error
        attestation_id = attestation["attestation_id"]
        if (
            attestation_id in attestations
            or attestation_id.casefold() in attestation_ids_casefolded
        ):
            raise CorpusError(
                f"duplicate exact-alpha attestation_id: {attestation_id}"
            )
        attestations[attestation_id] = attestation
        attestation_ids_casefolded.add(attestation_id.casefold())
    if not licenses or not sources or not artifacts or not cases:
        raise CorpusError("licenses, sources, artifacts, and cases must not be empty")

    for identifier, license_record in licenses.items():
        _require_known_keys(
            license_record,
            {
                "id",
                "spdx",
                "license_url",
                "source_page",
                "evidence_url",
                "evidence_sha256",
                "creator",
                "attribution",
                "distribution",
                "review_status",
                "reviewer",
                "review_date",
                "provenance_concerns",
            },
            f"license {identifier}",
        )
        _require_text(license_record.get("spdx"), f"license {identifier}.spdx")
        _validate_https_url(license_record.get("license_url"), f"license {identifier}.license_url")
        _validate_https_url(license_record.get("source_page"), f"license {identifier}.source_page")
        evidence_url = license_record.get("evidence_url")
        if evidence_url is not None:
            _validate_https_url(evidence_url, f"license {identifier}.evidence_url")
        _validate_sha256(
            license_record.get("evidence_sha256"), f"license {identifier}.evidence_sha256"
        )
        _require_text(license_record.get("creator"), f"license {identifier}.creator")
        _require_text(license_record.get("attribution"), f"license {identifier}.attribution")
        if license_record.get("distribution") not in ALLOWED_DISTRIBUTIONS:
            raise CorpusError(f"license {identifier} has an invalid distribution")
        if license_record.get("review_status") not in ALLOWED_REVIEW_STATUSES:
            raise CorpusError(f"license {identifier} has an invalid review_status")
        reviewer = _require_text(
            license_record.get("reviewer"), f"license {identifier}.reviewer"
        )
        review_date = _require_text(
            license_record.get("review_date"), f"license {identifier}.review_date"
        )
        try:
            parsed_review_date = date.fromisoformat(review_date)
        except ValueError as error:
            raise CorpusError(
                f"license {identifier}.review_date must be a real YYYY-MM-DD date"
            ) from error
        if parsed_review_date.isoformat() != review_date:
            raise CorpusError(f"license {identifier}.review_date must use YYYY-MM-DD")
        concerns = license_record.get("provenance_concerns")
        if not isinstance(concerns, str):
            raise CorpusError(f"license {identifier}.provenance_concerns must be a string")
        if license_record["review_status"] == "approved" and (
            "automated provenance audit" in reviewer.casefold()
            or "sign-off pending" in reviewer.casefold()
        ):
            raise CorpusError(
                f"license {identifier} cannot be approved by the pending automated review"
            )

    for identifier, source in sources.items():
        kind = source.get("kind")
        if kind == "generated":
            _require_known_keys(
                source,
                {
                    "id",
                    "kind",
                    "generator_id",
                    "recipe_contract_sha256",
                },
                f"source {identifier}",
            )
            if source.get("generator_id") not in {GENERATOR_ID, COMPOSITOR_ID}:
                raise CorpusError(
                    f"source {identifier} must use a registered corpus generator"
                )
            _validate_sha256(
                source.get("recipe_contract_sha256"),
                f"source {identifier}.recipe_contract_sha256",
            )
        elif kind in {"https-file", "https-zip"}:
            allowed_source_keys = {
                "id",
                "kind",
                "url",
                "sha256",
                "size_bytes",
                "upstream_sha1",
                "minimum_interval_seconds",
                "requires_contact",
            }
            if kind == "https-zip":
                allowed_source_keys.add("members")
            _require_known_keys(source, allowed_source_keys, f"source {identifier}")
            _validate_https_url(source.get("url"), f"source {identifier}.url")
            _validate_sha256(source.get("sha256"), f"source {identifier}.sha256")
            source_size = _validate_size(
                source.get("size_bytes"), f"source {identifier}.size_bytes"
            )
            if source_size > MAX_CORPUS_SOURCE_BYTES:
                raise CorpusError(
                    f"source {identifier} exceeds the corpus source byte limit"
                )
            upstream_sha1 = source.get("upstream_sha1")
            if upstream_sha1 is not None:
                upstream_sha1 = _require_text(
                    upstream_sha1, f"source {identifier}.upstream_sha1"
                )
                if not SHA1_PATTERN.fullmatch(upstream_sha1):
                    raise CorpusError(
                        f"source {identifier}.upstream_sha1 must be a lowercase "
                        "40-character SHA-1"
                    )
            interval = source.get("minimum_interval_seconds", 0.0)
            if (
                not isinstance(interval, (int, float))
                or isinstance(interval, bool)
                or not 0.0 <= float(interval) <= 60.0
            ):
                raise CorpusError(
                    f"source {identifier}.minimum_interval_seconds must be in [0,60]"
                )
            requires_contact = source.get("requires_contact", False)
            if not isinstance(requires_contact, bool):
                raise CorpusError(f"source {identifier}.requires_contact must be boolean")
            if kind == "https-zip":
                members = _require_dict(source.get("members"), f"source {identifier}.members")
                if not members:
                    raise CorpusError(f"source {identifier}.members must not be empty")
                seen_members: set[str] = set()
                for member_name, member_record_value in members.items():
                    safe_member = _validate_relative_path(
                        member_name, f"source {identifier} member"
                    )
                    if safe_member.casefold() in seen_members:
                        raise CorpusError(f"source {identifier} has duplicate case-folded members")
                    seen_members.add(safe_member.casefold())
                    member_record = _require_dict(
                        member_record_value, f"source {identifier} member {member_name}"
                    )
                    _require_known_keys(
                        member_record,
                        {"sha256", "size_bytes"},
                        f"source {identifier} member {member_name}",
                    )
                    _validate_sha256(
                        member_record.get("sha256"),
                        f"source {identifier} member {member_name}.sha256",
                    )
                    member_size = _validate_size(
                        member_record.get("size_bytes"),
                        f"source {identifier} member {member_name}.size_bytes",
                    )
                    if member_size > MAX_CORPUS_ARTIFACT_BYTES:
                        raise CorpusError(
                            f"source {identifier} member {member_name} exceeds "
                            "the artifact byte limit"
                        )
        else:
            raise CorpusError(f"source {identifier} has unsupported kind: {kind!r}")

    cache_paths: set[str] = set()
    for identifier, artifact in artifacts.items():
        _require_known_keys(
            artifact,
            {
                "id",
                "role",
                "source",
                "source_member",
                "cache_path",
                "media_type",
                "encoded_format",
                "mode",
                "width",
                "height",
                "exif_orientation",
                "sha256",
                "size_bytes",
                "license",
                "creator",
                "source_page",
                "attribution",
                "alpha_min",
                "alpha_max",
                "alpha_level_count",
                "alpha_partial_percent",
            },
            f"artifact {identifier}",
        )
        if artifact.get("role") not in ALLOWED_ROLES:
            raise CorpusError(f"artifact {identifier} has an invalid role")
        source_id = _validate_id(artifact.get("source"), f"artifact {identifier}.source")
        if source_id not in sources:
            raise CorpusError(f"artifact {identifier} references unknown source {source_id}")
        cache_path = _validate_relative_path(
            artifact.get("cache_path"), f"artifact {identifier}.cache_path"
        )
        if cache_path.casefold() in cache_paths:
            raise CorpusError(f"duplicate case-folded artifact cache path: {cache_path}")
        cache_paths.add(cache_path.casefold())
        _require_text(artifact.get("media_type"), f"artifact {identifier}.media_type")
        _require_text(artifact.get("encoded_format"), f"artifact {identifier}.encoded_format")
        mode = artifact.get("mode")
        if mode not in {"L", "RGB", "RGBA"}:
            raise CorpusError(f"artifact {identifier}.mode must be L, RGB, or RGBA")
        width = _validate_size(artifact.get("width"), f"artifact {identifier}.width")
        height = _validate_size(
            artifact.get("height"), f"artifact {identifier}.height"
        )
        if (
            width > MAX_CORPUS_IMAGE_SIDE
            or height > MAX_CORPUS_IMAGE_SIDE
            or width * height > MAX_CORPUS_IMAGE_PIXELS
        ):
            raise CorpusError(f"artifact {identifier} exceeds corpus image limits")
        orientation = artifact.get("exif_orientation")
        if not isinstance(orientation, int) or orientation not in range(1, 9):
            raise CorpusError(f"artifact {identifier}.exif_orientation must be in 1..8")
        _validate_sha256(artifact.get("sha256"), f"artifact {identifier}.sha256")
        artifact_size = _validate_size(
            artifact.get("size_bytes"), f"artifact {identifier}.size_bytes"
        )
        if artifact_size > MAX_CORPUS_ARTIFACT_BYTES:
            raise CorpusError(f"artifact {identifier} exceeds the artifact byte limit")
        alpha_level_count = artifact.get("alpha_level_count")
        if alpha_level_count is not None:
            _validate_size(
                alpha_level_count, f"artifact {identifier}.alpha_level_count"
            )
            if alpha_level_count > 256:
                raise CorpusError(
                    f"artifact {identifier}.alpha_level_count must not exceed 256"
                )
        alpha_partial_percent = artifact.get("alpha_partial_percent")
        if alpha_partial_percent is not None and (
            not isinstance(alpha_partial_percent, (int, float))
            or isinstance(alpha_partial_percent, bool)
            or not 0.0 <= float(alpha_partial_percent) <= 100.0
        ):
            raise CorpusError(
                f"artifact {identifier}.alpha_partial_percent must be in [0,100]"
            )
        alpha_min = artifact.get("alpha_min")
        alpha_max = artifact.get("alpha_max")
        if (alpha_min is None) != (alpha_max is None):
            raise CorpusError(
                f"artifact {identifier} must declare alpha_min and alpha_max together"
            )
        if alpha_min is not None:
            if (
                not isinstance(alpha_min, int)
                or isinstance(alpha_min, bool)
                or not isinstance(alpha_max, int)
                or isinstance(alpha_max, bool)
                or not 0 <= alpha_min <= alpha_max <= 255
            ):
                raise CorpusError(
                    f"artifact {identifier} alpha_min/alpha_max must be bytes in order"
                )
        if artifact["role"] == "input" and mode == "RGBA":
            if (
                alpha_min is None
                or alpha_level_count is None
                or alpha_partial_percent is None
            ):
                raise CorpusError(
                    f"RGBA input artifact {identifier} requires complete alpha statistics"
                )
            if (alpha_min == alpha_max) != (alpha_level_count == 1):
                raise CorpusError(
                    f"artifact {identifier} alpha level count conflicts with its range"
                )
        license_id = _validate_id(artifact.get("license"), f"artifact {identifier}.license")
        if license_id not in licenses:
            raise CorpusError(f"artifact {identifier} references unknown license {license_id}")
        _require_text(artifact.get("creator"), f"artifact {identifier}.creator")
        _validate_https_url(artifact.get("source_page"), f"artifact {identifier}.source_page")
        _require_text(artifact.get("attribution"), f"artifact {identifier}.attribution")
        source = sources[source_id]
        member = artifact.get("source_member")
        if source["kind"] == "https-zip":
            member_name = _validate_relative_path(member, f"artifact {identifier}.source_member")
            if member_name not in source["members"]:
                raise CorpusError(f"artifact {identifier} references an undeclared ZIP member")
            member_record = source["members"][member_name]
            if (
                artifact["sha256"] != member_record["sha256"]
                or artifact["size_bytes"] != member_record["size_bytes"]
            ):
                raise CorpusError(f"artifact {identifier} identity differs from its ZIP member")
        elif member is not None:
            raise CorpusError(f"artifact {identifier} has source_member for a non-ZIP source")
        elif source["kind"] == "https-file":
            if (
                artifact["sha256"] != source["sha256"]
                or artifact["size_bytes"] != source["size_bytes"]
            ):
                raise CorpusError(f"artifact {identifier} identity differs from its source")

    used_artifacts: set[str] = set()
    for identifier, case in cases.items():
        _require_known_keys(
            case,
            {
                "id",
                "source_group",
                "input",
                "alpha",
                "primary_category",
                "tags",
                "origin",
                "evidence_tier",
                "aspect",
                "source_mode",
                "source_alpha_nonopaque",
                "target_semantics",
                "evaluation_regions",
                "human_review_slices",
                "generation",
                "composition",
                "ground_truth_attestation",
            },
            f"case {identifier}",
        )
        source_group = _validate_id(case.get("source_group"), f"case {identifier}.source_group")
        if not source_group:
            raise CorpusError(f"case {identifier} must have a source_group")
        input_id = _validate_id(case.get("input"), f"case {identifier}.input")
        alpha_id = _validate_id(case.get("alpha"), f"case {identifier}.alpha")
        if input_id not in artifacts or artifacts[input_id]["role"] != "input":
            raise CorpusError(f"case {identifier} input must reference an input artifact")
        if alpha_id not in artifacts or artifacts[alpha_id]["role"] != "alpha":
            raise CorpusError(f"case {identifier} alpha must reference an alpha artifact")
        if input_id in used_artifacts or alpha_id in used_artifacts:
            raise CorpusError(f"case {identifier} reuses an artifact owned by another case")
        used_artifacts.update((input_id, alpha_id))
        category = _validate_id(
            case.get("primary_category"), f"case {identifier}.primary_category"
        )
        if category not in required_categories:
            raise CorpusError(f"case {identifier} uses unplanned primary category {category}")
        tags = _require_list(case.get("tags"), f"case {identifier}.tags")
        if not tags:
            raise CorpusError(f"case {identifier}.tags must not be empty")
        if len({_validate_id(tag, f"case {identifier} tag") for tag in tags}) != len(tags):
            raise CorpusError(f"case {identifier}.tags must be unique")
        if case.get("origin") not in ALLOWED_ORIGINS:
            raise CorpusError(f"case {identifier} has an invalid origin")
        if case.get("evidence_tier") not in ALLOWED_EVIDENCE_TIERS:
            raise CorpusError(f"case {identifier} has an invalid evidence_tier")
        if case.get("aspect") not in ALLOWED_ASPECTS:
            raise CorpusError(f"case {identifier} has an invalid aspect")
        if case.get("source_mode") not in {"RGB", "RGBA"}:
            raise CorpusError(f"case {identifier}.source_mode must be RGB or RGBA")
        if not isinstance(case.get("source_alpha_nonopaque"), bool):
            raise CorpusError(f"case {identifier}.source_alpha_nonopaque must be boolean")
        if case.get("target_semantics") != "final-output-alpha":
            raise CorpusError(f"case {identifier} must use final-output-alpha semantics")
        regions = _require_list(
            case.get("evaluation_regions"),
            f"case {identifier}.evaluation_regions",
        )
        if "full-frame" not in regions:
            raise CorpusError(f"case {identifier} must include full-frame evaluation")
        slices = _require_list(
            case.get("human_review_slices"),
            f"case {identifier}.human_review_slices",
        )
        if not slices:
            raise CorpusError(f"case {identifier} needs at least one human review slice")
        input_artifact = artifacts[input_id]
        alpha_artifact = artifacts[alpha_id]
        swaps_dimensions = input_artifact["exif_orientation"] >= 5
        expected_width = (
            input_artifact["height"] if swaps_dimensions else input_artifact["width"]
        )
        expected_height = (
            input_artifact["width"] if swaps_dimensions else input_artifact["height"]
        )
        expected_aspect = (
            "square"
            if expected_width == expected_height
            else "landscape"
            if expected_width > expected_height
            else "portrait"
        )
        if case["aspect"] != expected_aspect:
            raise CorpusError(
                f"case {identifier} aspect {case['aspect']} differs from oriented "
                f"dimensions {expected_width}x{expected_height}"
            )
        if (alpha_artifact["width"], alpha_artifact["height"]) != (
            expected_width,
            expected_height,
        ):
            raise CorpusError(f"case {identifier} alpha dimensions do not match oriented input")
        if input_artifact["mode"] != case["source_mode"]:
            raise CorpusError(f"case {identifier} source_mode differs from its input artifact")
        expected_nonopaque = (
            input_artifact["mode"] == "RGBA" and input_artifact["alpha_min"] < 255
        )
        if case["source_alpha_nonopaque"] != expected_nonopaque:
            raise CorpusError(
                f"case {identifier} source_alpha_nonopaque conflicts with input alpha statistics"
            )
        generation = case.get("generation")
        composition = case.get("composition")
        if generation is not None and composition is not None:
            raise CorpusError(f"case {identifier} cannot be both procedural and composited")
        if generation is not None:
            generation = _require_dict(generation, f"case {identifier}.generation")
            _require_known_keys(
                generation, {"parameters"}, f"case {identifier}.generation"
            )
            if input_artifact["source"] != alpha_artifact["source"]:
                raise CorpusError(f"generated case {identifier} artifacts must share a source")
            if sources[input_artifact["source"]]["kind"] != "generated":
                raise CorpusError(
                    f"case {identifier} has generation parameters for a remote source"
                )
            if sources[input_artifact["source"]]["generator_id"] != GENERATOR_ID:
                raise CorpusError(f"case {identifier} uses the wrong procedural generator")
            parameters = _require_dict(
                generation.get("parameters"), f"case {identifier}.generation.parameters"
            )
            if parameters.get("input_mode") != case["source_mode"]:
                raise CorpusError(
                    f"case {identifier} generation input_mode differs from source_mode"
                )
        elif composition is not None:
            composition = _require_dict(composition, f"case {identifier}.composition")
            _require_known_keys(
                composition,
                {"foreground", "parameters"},
                f"case {identifier}.composition",
            )
            if input_artifact["source"] != alpha_artifact["source"]:
                raise CorpusError(f"composited case {identifier} artifacts must share a source")
            composite_source = sources[input_artifact["source"]]
            if (
                composite_source["kind"] != "generated"
                or composite_source["generator_id"] != COMPOSITOR_ID
            ):
                raise CorpusError(f"case {identifier} does not use the registered compositor")
            foreground_id = _validate_id(
                composition.get("foreground"), f"case {identifier}.composition.foreground"
            )
            if foreground_id not in artifacts or artifacts[foreground_id]["role"] != "foreground":
                raise CorpusError(f"case {identifier} composition needs a foreground artifact")
            foreground_source = sources[artifacts[foreground_id]["source"]]
            if foreground_source["kind"] == "generated":
                raise CorpusError(
                    f"case {identifier} foreground must be a hash-pinned remote artifact"
                )
            parameters = _require_dict(
                composition.get("parameters"), f"case {identifier}.composition.parameters"
            )
            if parameters.get("aspect") != case["aspect"]:
                raise CorpusError(f"case {identifier} composition aspect differs from case aspect")
            if case["origin"] != "generated-composite" or case["source_mode"] != "RGB":
                raise CorpusError(
                    f"case {identifier} composition must be an RGB generated-composite"
                )
        elif sources[input_artifact["source"]]["kind"] == "generated":
            raise CorpusError(f"case {identifier} is missing generation or composition parameters")

        evidence_tier = case["evidence_tier"]
        if evidence_tier == "exact-procedural-alpha" and generation is None:
            raise CorpusError(
                f"case {identifier} exact procedural evidence requires generation parameters"
            )
        attestation_binding = case.get("ground_truth_attestation")
        if evidence_tier == "exact-recomposited-alpha":
            _validate_exact_recomposited_attestation(
                identifier,
                case,
                attestation_binding,
                attestations,
                artifacts,
                sources,
                licenses,
            )
        elif attestation_binding is not None:
            raise CorpusError(
                f"case {identifier} may bind ground-truth attestation only when "
                "evidence_tier is exact-recomposited-alpha"
            )

    referenced_attestations = {
        case["ground_truth_attestation"]["attestation_id"]
        for case in cases.values()
        if case.get("ground_truth_attestation") is not None
    }
    unreferenced_attestations = sorted(set(attestations) - referenced_attestations)
    if unreferenced_attestations:
        raise CorpusError(
            "exact-alpha registry contains unreferenced attestations: "
            f"{unreferenced_attestations}"
        )

    # A source group may intentionally contain multiple variants, but one immutable
    # natural foreground/input identity must never be split across several labels to
    # inflate group-balanced coverage or quality gates.
    identity_groups: dict[str, str] = {}
    for identifier, case in cases.items():
        identity = case_provenance_identity(case, artifacts)
        if identity is None:
            continue
        previous_group = identity_groups.setdefault(identity, case["source_group"])
        if previous_group != case["source_group"]:
            raise CorpusError(
                f"cases split provenance identity {identity} across source groups "
                f"{previous_group} and {case['source_group']}"
            )


def case_provenance_identity(
    case: dict[str, Any], artifacts: dict[str, dict[str, Any]]
) -> str | None:
    """Return the immutable identity behind one independently sourced case."""

    composition = case.get("composition")
    if composition is not None:
        foreground = artifacts[composition["foreground"]]
        return f"foreground-sha256:{foreground['sha256']}"
    if case["origin"] == "natural-source":
        source_input = artifacts[case["input"]]
        return f"input-sha256:{source_input['sha256']}"
    return None


def coverage_report(manifest: dict[str, Any]) -> dict[str, Any]:
    validate_manifest(manifest)
    requirements = manifest["coverage_requirements"]
    cases = manifest["cases"]
    artifacts = {item["id"]: item for item in manifest["artifacts"]}
    category_counts = Counter(item["primary_category"] for item in cases)
    aspect_counts = Counter(item["aspect"] for item in cases)
    orientations = sorted({artifacts[item["input"]]["exif_orientation"] for item in cases})
    natural_identities = {
        case_provenance_identity(item, artifacts)
        for item in cases
        if item["origin"] in {"natural-source", "generated-composite"}
    }
    rgba_count = sum(item["source_mode"] == "RGBA" for item in cases)
    nonopaque_rgba_count = sum(
        item["source_mode"] == "RGBA" and item["source_alpha_nonopaque"]
        for item in cases
    )
    checks: dict[str, dict[str, Any]] = {
        "minimum_cases": {
            "actual": len(cases),
            "required": requirements["minimum_cases"],
            "passed": len(cases) >= requirements["minimum_cases"],
        },
        "minimum_natural_source_groups": {
            "actual": len(natural_identities),
            "required": requirements["minimum_natural_source_groups"],
            "passed": len(natural_identities)
            >= requirements["minimum_natural_source_groups"],
        },
        "required_exif_orientations": {
            "actual": orientations,
            "required": requirements["required_exif_orientations"],
            "passed": orientations == requirements["required_exif_orientations"],
        },
        "minimum_rgba_inputs": {
            "actual": rgba_count,
            "required": requirements["minimum_rgba_inputs"],
            "passed": rgba_count >= requirements["minimum_rgba_inputs"],
        },
        "minimum_nonopaque_rgba_inputs": {
            "actual": nonopaque_rgba_count,
            "required": requirements["minimum_nonopaque_rgba_inputs"],
            "passed": nonopaque_rgba_count >= requirements["minimum_nonopaque_rgba_inputs"],
        },
    }
    for category, required in requirements["required_primary_categories"].items():
        actual = category_counts[category]
        checks[f"primary_category:{category}"] = {
            "actual": actual,
            "required": required,
            "passed": actual >= required,
        }
    for aspect, required in requirements["minimum_aspect_counts"].items():
        actual = aspect_counts[aspect]
        checks[f"aspect:{aspect}"] = {
            "actual": actual,
            "required": required,
            "passed": actual >= required,
        }
    return {"passed": all(item["passed"] for item in checks.values()), "checks": checks}


def license_report(manifest: dict[str, Any], *, mode: str) -> dict[str, Any]:
    validate_manifest(manifest)
    if mode not in {"development", "release"}:
        raise CorpusError("license mode must be development or release")
    licenses = {item["id"]: item for item in manifest["licenses"]}
    artifacts = manifest["artifacts"]
    used_ids = sorted({item["license"] for item in artifacts})
    checks: dict[str, dict[str, Any]] = {}
    for identifier in used_ids:
        record = licenses[identifier]
        passed = record["review_status"] in {"approved", "pending"}
        if mode == "release":
            passed = (
                record["review_status"] == "approved"
                and record["distribution"] == "redistributable"
            )
        checks[identifier] = {
            "review_status": record["review_status"],
            "distribution": record["distribution"],
            "passed": passed,
        }
    return {"passed": all(item["passed"] for item in checks.values()), "checks": checks}


def quality_evidence_report(manifest: dict[str, Any]) -> dict[str, Any]:
    """Report whether exact evidence is broad enough to permit promotion."""

    validate_manifest(manifest)
    requirements = manifest["quality_gate_requirements"]
    artifacts = {item["id"]: item for item in manifest["artifacts"]}
    exact_cases = [
        case
        for case in manifest["cases"]
        if case["evidence_tier"]
        in {"exact-procedural-alpha", "exact-recomposited-alpha"}
    ]
    represented_categories = {
        case["primary_category"] for case in exact_cases
    }
    required_categories = set(requirements["required_exact_categories"])
    missing_categories = sorted(required_categories.difference(represented_categories))
    recomposited_cases = [
        case
        for case in exact_cases
        if case["evidence_tier"] == "exact-recomposited-alpha"
    ]
    recomposited_identities = {
        case_provenance_identity(case, artifacts) for case in recomposited_cases
    }
    recomposited_identities.discard(None)
    recomposited_groups = sorted(
        {case["source_group"] for case in recomposited_cases}
    )
    required_groups = requirements["minimum_exact_recomposited_source_groups"]
    checks = {
        "required_exact_categories": {
            "actual": sorted(represented_categories),
            "required": sorted(required_categories),
            "missing": missing_categories,
            "passed": not missing_categories,
        },
        "minimum_exact_recomposited_source_groups": {
            "actual": len(recomposited_identities),
            "required": required_groups,
            "source_groups": recomposited_groups,
            "provenance_identities": sorted(recomposited_identities),
            "passed": len(recomposited_identities) >= required_groups,
        },
    }
    return {"passed": all(check["passed"] for check in checks.values()), "checks": checks}


def _inside(candidate: Path, parent: Path) -> bool:
    try:
        candidate.relative_to(parent)
        return True
    except ValueError:
        return False


def require_external_cache(cache_root: Path, repository_root: Path) -> tuple[Path, Path]:
    repository = repository_root.resolve()
    cache = cache_root.resolve()
    if cache == repository or _inside(cache, repository):
        raise CorpusError("corpus cache must be outside the repository")
    if _inside(repository, cache):
        raise CorpusError("corpus cache must not contain the repository")
    return cache, repository


def _safe_cache_path(cache_root: Path, relative_path: str) -> Path:
    """Resolve one validated cache path without following planted symlinks."""

    relative = _validate_relative_path(relative_path, "cache artifact path")
    cache = cache_root.resolve()
    candidate = cache.joinpath(*PurePosixPath(relative).parts)
    current = cache
    for part in PurePosixPath(relative).parts:
        current /= part
        if current.is_symlink():
            raise CorpusError(f"corpus cache path must not use symlinks: {relative}")
    resolved = candidate.resolve(strict=False)
    if not _inside(resolved, cache):
        raise CorpusError(f"corpus cache path escapes cache root: {relative}")
    return candidate


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        temporary.unlink(missing_ok=True)
        raise


def _validate_contact(contact: str | None) -> str | None:
    if contact is None:
        return None
    if not isinstance(contact, str) or not contact.strip() or any(
        character.isspace() or ord(character) < 32 for character in contact
    ):
        raise CorpusError("download contact must be a whitespace-free mailto: or HTTPS URL")
    parsed = urllib.parse.urlsplit(contact)
    if parsed.query or parsed.fragment:
        raise CorpusError("download contact must not contain a query or fragment")
    if parsed.scheme == "mailto" and parsed.path and "@" in parsed.path:
        domain = parsed.path.rsplit("@", 1)[1].casefold()
        if domain not in {"example.com", "example.net", "example.org"}:
            return contact
    if (
        parsed.scheme == "https"
        and parsed.netloc
        and not parsed.username
        and not parsed.password
        and parsed.hostname not in {"example.com", "example.net", "example.org"}
    ):
        return contact
    raise CorpusError("download contact must be a mailto: address or HTTPS URL")


class _SameOriginHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Permit redirects only within the declared HTTPS origin."""

    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> urllib.request.Request | None:
        original = urllib.parse.urlsplit(request.full_url)
        redirected = urllib.parse.urlsplit(new_url)
        try:
            original_port = original.port or 443
            redirected_port = redirected.port or 443
        except ValueError as error:
            raise CorpusError("download redirect contains an invalid port") from error
        same_origin = (
            original.scheme == "https"
            and redirected.scheme == "https"
            and redirected.hostname == original.hostname
            and redirected_port == original_port
        )
        if (
            not same_origin
            or redirected.username is not None
            or redirected.password is not None
        ):
            raise CorpusError(
                "download redirects must remain on the declared HTTPS origin"
            )
        return super().redirect_request(
            request, file_pointer, code, message, headers, new_url
        )


def _download(
    source: dict[str, Any],
    destination: Path,
    *,
    contact: str | None,
    last_request_by_host: dict[str, float],
) -> bool:
    if destination.is_file():
        actual_hash, actual_size = sha256_file(destination)
        if actual_hash == source["sha256"] and actual_size == source["size_bytes"]:
            return False

    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".part", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        contact = _validate_contact(contact)
        if source.get("requires_contact", False) and contact is None:
            raise CorpusError(
                f"source {source['id']} requires --contact with a maintainer email or URL"
            )
        parsed_source = urllib.parse.urlsplit(source["url"])
        host = parsed_source.hostname or parsed_source.netloc
        minimum_interval = float(source.get("minimum_interval_seconds", 0.0))
        previous_request = last_request_by_host.get(host)
        if previous_request is not None and minimum_interval > 0.0:
            remaining = minimum_interval - (time.monotonic() - previous_request)
            if remaining > 0.0:
                time.sleep(remaining)
        user_agent = "BG-Destroyer-9000-golden-corpus/0.1"
        if contact is not None:
            user_agent += f" ({contact})"
        request = urllib.request.Request(
            source["url"], headers={"User-Agent": user_agent}
        )
        opener = urllib.request.build_opener(_SameOriginHttpsRedirectHandler())
        digest = hashlib.sha256()
        size = 0
        with os.fdopen(descriptor, "wb") as output:
            try:
                with opener.open(request, timeout=120) as response:
                    last_request_by_host[host] = time.monotonic()
                    if urllib.parse.urlsplit(response.geturl()).scheme != "https":
                        raise CorpusError(f"source {source['id']} redirected away from HTTPS")
                    while chunk := response.read(1024 * 1024):
                        size += len(chunk)
                        if size > source["size_bytes"]:
                            raise CorpusError(
                                f"source {source['id']} exceeded its declared byte size"
                            )
                        output.write(chunk)
                        digest.update(chunk)
            except urllib.error.HTTPError as error:
                last_request_by_host[host] = time.monotonic()
                if error.code == 429:
                    retry_after = error.headers.get("Retry-After", "unspecified")
                    raise CorpusError(
                        f"source {source['id']} rate limited the download; "
                        f"honor Retry-After {retry_after!r} before rerunning"
                    ) from error
                raise CorpusError(
                    f"source {source['id']} returned HTTP {error.code}"
                ) from error
            except urllib.error.URLError as error:
                raise CorpusError(
                    f"source {source['id']} download failed: {error.reason}"
                ) from error
            except (TimeoutError, OSError) as error:
                raise CorpusError(
                    f"source {source['id']} download failed: {error}"
                ) from error
            output.flush()
            os.fsync(output.fileno())
        if digest.hexdigest() != source["sha256"] or size != source["size_bytes"]:
            raise CorpusError(
                f"download identity mismatch for source {source['id']}: "
                f"got {size} bytes/{digest.hexdigest()}"
            )
        os.replace(temporary, destination)
        return True
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        temporary.unlink(missing_ok=True)
        raise


def _validate_zip_inventory(source: dict[str, Any], archive: zipfile.ZipFile) -> None:
    seen: set[str] = set()
    for info in archive.infolist():
        if "\\" in info.filename:
            raise CorpusError(f"ZIP source {source['id']} contains a backslash path")
        path = PurePosixPath(info.filename)
        if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
            raise CorpusError(f"ZIP source {source['id']} contains an unsafe path")
        folded = info.filename.casefold()
        if folded in seen:
            raise CorpusError(f"ZIP source {source['id']} contains duplicate case-folded paths")
        seen.add(folded)
        file_type = (info.external_attr >> 16) & 0xF000
        if file_type == stat.S_IFLNK:
            raise CorpusError(f"ZIP source {source['id']} contains a symlink")


def _zip_member_bytes(source: dict[str, Any], archive_path: Path, member: str) -> bytes:
    try:
        with zipfile.ZipFile(archive_path) as archive:
            _validate_zip_inventory(source, archive)
            info = archive.getinfo(member)
            if info.is_dir():
                raise CorpusError(f"ZIP member {member} is a directory")
            expected = source["members"][member]
            if info.file_size != expected["size_bytes"]:
                raise CorpusError(f"ZIP member size mismatch for {member}")
            if info.file_size > 512 * 1024 * 1024:
                raise CorpusError(f"ZIP member {member} exceeds the expansion limit")
            data = archive.read(info)
    except (KeyError, zipfile.BadZipFile) as error:
        raise CorpusError(f"cannot read ZIP member {member}: {error}") from error
    if len(data) != expected["size_bytes"] or sha256_bytes(data) != expected["sha256"]:
        raise CorpusError(f"ZIP member identity mismatch for {member}")
    return data


def _verify_generated_artifact(
    generated: GeneratedArtifact, specification: dict[str, Any], artifact_id: str
) -> None:
    checks = {
        "sha256": generated.sha256,
        "size_bytes": generated.size_bytes,
        "media_type": generated.media_type,
        "encoded_format": generated.encoded_format,
        "mode": generated.mode,
        "width": generated.width,
        "height": generated.height,
        "exif_orientation": generated.exif_orientation,
    }
    for name, actual in checks.items():
        if actual != specification[name]:
            raise CorpusError(
                f"generated artifact {artifact_id} {name} mismatch: "
                f"expected {specification[name]!r}, got {actual!r}"
            )


def materialize(
    manifest: dict[str, Any],
    cache_root: Path,
    repository_root: Path,
    *,
    offline: bool = False,
    contact: str | None = None,
) -> MaterializationSummary:
    validate_manifest(manifest)
    cache, _ = require_external_cache(cache_root, repository_root)
    cache.mkdir(parents=True, exist_ok=True)
    sources = {item["id"]: item for item in manifest["sources"]}
    artifacts = {item["id"]: item for item in manifest["artifacts"]}
    downloaded = 0
    generated = 0
    composited = 0
    last_request_by_host: dict[str, float] = {}

    for case in manifest["cases"]:
        generation = case.get("generation")
        if generation is None:
            continue
        pair = generate_pair(generation["parameters"])
        input_spec = artifacts[case["input"]]
        alpha_spec = artifacts[case["alpha"]]
        _verify_generated_artifact(pair.input, input_spec, input_spec["id"])
        _verify_generated_artifact(pair.alpha, alpha_spec, alpha_spec["id"])
        _atomic_write(
            _safe_cache_path(cache, input_spec["cache_path"]), pair.input.data
        )
        _atomic_write(
            _safe_cache_path(cache, alpha_spec["cache_path"]), pair.alpha.data
        )
        generated += 1

    for artifact in manifest["artifacts"]:
        source = sources[artifact["source"]]
        if source["kind"] == "generated":
            continue
        destination = _safe_cache_path(cache, artifact["cache_path"])
        if destination.is_file():
            actual_hash, actual_size = sha256_file(destination)
            if actual_hash == artifact["sha256"] and actual_size == artifact["size_bytes"]:
                continue
        if offline:
            raise CorpusError(f"offline corpus cache is missing artifact {artifact['id']}")
        if source["kind"] == "https-file":
            if _download(
                source,
                destination,
                contact=contact,
                last_request_by_host=last_request_by_host,
            ):
                downloaded += 1
        elif source["kind"] == "https-zip":
            archive_path = _safe_cache_path(cache, f".sources/{source['id']}.zip")
            if _download(
                source,
                archive_path,
                contact=contact,
                last_request_by_host=last_request_by_host,
            ):
                downloaded += 1
            data = _zip_member_bytes(source, archive_path, artifact["source_member"])
            _atomic_write(destination, data)

    for case in manifest["cases"]:
        composition = case.get("composition")
        if composition is None:
            continue
        foreground_spec = artifacts[composition["foreground"]]
        foreground_path = _safe_cache_path(cache, foreground_spec["cache_path"])
        pair = compose_foreground(
            _read_verified_artifact_file(
                foreground_path,
                foreground_spec,
                f"foreground artifact {foreground_spec['id']}",
            ),
            composition["parameters"],
        )
        input_spec = artifacts[case["input"]]
        alpha_spec = artifacts[case["alpha"]]
        _verify_generated_artifact(pair.input, input_spec, input_spec["id"])
        _verify_generated_artifact(pair.alpha, alpha_spec, alpha_spec["id"])
        _atomic_write(
            _safe_cache_path(cache, input_spec["cache_path"]), pair.input.data
        )
        _atomic_write(
            _safe_cache_path(cache, alpha_spec["cache_path"]), pair.alpha.data
        )
        composited += 1

    verified = verify_materialized(manifest, cache)
    return MaterializationSummary(generated, composited, downloaded, verified)


def _image_identity(path: Path) -> tuple[str, int, int, int]:
    try:
        with Image.open(path) as image:
            orientation = int(image.getexif().get(274, 1))
            # Pillow normalizes TIFF orientation metadata while loading pixels, so
            # capture the encoded value first.
            image.load()
            return image.mode, image.width, image.height, orientation
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CorpusError(f"cannot decode corpus image {path.name}: {error}") from error


def _rgba_alpha_statistics(path: Path) -> tuple[int, int, int, float]:
    try:
        with Image.open(path) as image:
            image.load()
            if image.mode != "RGBA":
                raise CorpusError(
                    f"cannot inspect non-RGBA alpha statistics for {path.name}"
                )
            histogram = image.getchannel("A").histogram()
            pixel_count = image.width * image.height
    except CorpusError:
        raise
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CorpusError(f"cannot inspect RGBA input {path.name}: {error}") from error
    alpha_min = next(index for index, count in enumerate(histogram) if count)
    alpha_max = max(index for index, count in enumerate(histogram) if count)
    alpha_level_count = sum(count > 0 for count in histogram)
    alpha_partial_percent = round(
        sum(histogram[1:255]) * 100.0 / pixel_count,
        6,
    )
    return alpha_min, alpha_max, alpha_level_count, alpha_partial_percent


def verify_materialized(manifest: dict[str, Any], cache_root: Path) -> int:
    validate_manifest(manifest)
    cache = cache_root.resolve()
    artifacts = {item["id"]: item for item in manifest["artifacts"]}
    for identifier, artifact in artifacts.items():
        path = _safe_cache_path(cache, artifact["cache_path"])
        if not path.is_file():
            raise CorpusError(f"missing corpus artifact {identifier}")
        actual_hash, actual_size = sha256_file(path)
        if actual_hash != artifact["sha256"] or actual_size != artifact["size_bytes"]:
            raise CorpusError(f"artifact identity mismatch for {identifier}")
        mode, width, height, orientation = _image_identity(path)
        expected = (
            artifact["mode"],
            artifact["width"],
            artifact["height"],
            artifact["exif_orientation"],
        )
        if (mode, width, height, orientation) != expected:
            raise CorpusError(
                f"decoded identity mismatch for {identifier}: "
                f"expected {expected}, got {(mode, width, height, orientation)}"
            )

    for case in manifest["cases"]:
        input_artifact = artifacts[case["input"]]
        input_path = _safe_cache_path(cache, input_artifact["cache_path"])
        if input_artifact["mode"] == "RGBA":
            actual_alpha = _rgba_alpha_statistics(input_path)
            expected_alpha = (
                input_artifact["alpha_min"],
                input_artifact["alpha_max"],
                input_artifact["alpha_level_count"],
                float(input_artifact["alpha_partial_percent"]),
            )
            if actual_alpha != expected_alpha:
                raise CorpusError(
                    f"RGBA alpha statistics mismatch for {input_artifact['id']}: "
                    f"expected {expected_alpha}, got {actual_alpha}"
                )
        alpha_path = _safe_cache_path(cache, artifacts[case["alpha"]]["cache_path"])
        orientation = input_artifact["exif_orientation"]
        oriented_size = (
            (input_artifact["height"], input_artifact["width"])
            if orientation >= 5
            else (input_artifact["width"], input_artifact["height"])
        )
        try:
            with Image.open(alpha_path) as alpha:
                if alpha.mode != "L":
                    raise CorpusError(f"case {case['id']} alpha is not grayscale")
                alpha_size = alpha.size
                minimum, maximum = alpha.getextrema()
                target_alpha = alpha.copy()
        except (OSError, UnidentifiedImageError, ValueError) as error:
            raise CorpusError(f"cannot verify case {case['id']}: {error}") from error
        if oriented_size != alpha_size:
            raise CorpusError(f"case {case['id']} oriented dimensions differ from alpha")
        if not 0 <= minimum <= maximum <= 255:
            raise CorpusError(f"case {case['id']} alpha is outside [0,255]")
        if input_artifact["mode"] == "RGBA":
            try:
                oriented_source, _, _, _ = decode_oriented_image(
                    _read_verified_artifact_file(
                        input_path,
                        input_artifact,
                        f"input artifact {input_artifact['id']}",
                    )
                )
                source_alpha = oriented_source.getchannel("A")
                excess = ImageChops.subtract(target_alpha, source_alpha)
                if excess.getextrema()[1] > 0:
                    raise CorpusError(
                        f"case {case['id']} target alpha exceeds oriented source alpha"
                    )
            except CorpusError:
                raise
            except (OSError, UnidentifiedImageError, ValueError) as error:
                raise CorpusError(
                    f"cannot verify source-alpha bound for case {case['id']}: {error}"
                ) from error
    return len(artifacts)


def audit_repository_media(repository_root: Path) -> list[str]:
    corpus_root = repository_root / "quality" / "golden"
    if not corpus_root.exists():
        return []
    allowed_suffixes = {".json", ".md"}
    return sorted(
        path.relative_to(repository_root).as_posix()
        for path in corpus_root.rglob("*")
        if path.is_symlink()
        or (path.is_file() and path.suffix.casefold() not in allowed_suffixes)
    )


def manifest_summary(manifest: dict[str, Any], *, mode: str) -> dict[str, Any]:
    coverage = coverage_report(manifest)
    licenses = license_report(manifest, mode=mode)
    quality_evidence = quality_evidence_report(manifest)
    status_eligible = mode == "development" or manifest["status"] in {
        "release-candidate",
        "frozen",
    }
    status_eligibility = {
        "actual": manifest["status"],
        "required": (
            "any valid status"
            if mode == "development"
            else "release-candidate or frozen"
        ),
        "passed": status_eligible,
    }
    passed = coverage["passed"] and licenses["passed"] and status_eligible
    if mode == "release":
        passed = passed and quality_evidence["passed"]
    return {
        "schema_version": manifest["schema_version"],
        "corpus_id": manifest["corpus_id"],
        "status": manifest["status"],
        "exact_alpha_attestation_registry": dict(
            manifest["exact_alpha_attestation_registry"]
        ),
        "exact_alpha_attestation_count": len(
            manifest["exact_alpha_attestations"]
        ),
        "case_count": len(manifest["cases"]),
        "source_count": len(manifest["sources"]),
        "artifact_count": len(manifest["artifacts"]),
        "coverage": coverage,
        "licenses": licenses,
        "quality_evidence": quality_evidence,
        "status_eligibility": status_eligibility,
        "passed": passed,
    }
