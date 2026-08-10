"""Content-addressed contract for the automatic alpha-quality promotion gate.

The checked-in JSON document is an audit artifact, not runtime configuration. This
module supports exactly one byte identity and verifies that its declared formulas,
policy, and reference vectors still agree with the executable implementation. A
semantic change therefore requires a new protocol ID and an intentional code change;
editing a threshold in JSON cannot silently move the release gate.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from export_tools.golden_metrics import (
    CONNECTIVITY_LEVELS,
    CONNECTIVITY_PHI_THRESHOLD,
    FOREGROUND_THRESHOLD,
    GRADIENT_KERNEL_EPSILON,
    GRADIENT_NORMALIZATION,
    GRADIENT_SIGMA,
    OPAQUE_TOLERANCE,
    PROTOCOL_ID,
    alpha_quality_metrics,
)


METRIC_CONTRACT_ID = "bgd-alpha-quality-v1"
METRIC_CONTRACT_PATH = "metric-contract.json"
METRIC_CONTRACT_SHA256 = (
    "a01abc803b56bfcb59a2282384aa6c5533affe5c311fe315698d0447f3206822"
)
METRIC_CONTRACT_SIZE_BYTES = 5_050
MAX_METRIC_CONTRACT_BYTES = 1024 * 1024
METRIC_NAMES = (
    "sad",
    "mse",
    "gradient",
    "connectivity",
    "opaque_recall",
    "empty_scene_false_positive",
)
AUTOMATIC_GATE_EVIDENCE_TIERS = frozenset(
    {"exact-procedural-alpha", "exact-recomposited-alpha"}
)
GROUP_BALANCED_SAD_RATIO_MAX = 0.80
CATEGORY_SAD_RATIO_MAX = 1.05
RATIO_DENOMINATOR_FLOOR = 1e-6
AUTOMATIC_GATE_REMOVAL_STRENGTH = 50
OPAQUE_RECALL_MINIMUM = 0.98
EMPTY_FALSE_POSITIVE_MAXIMUM = 0.001
EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM = 0.01
REFERENCE_ABSOLUTE_TOLERANCE = 1e-12
REFERENCE_RELATIVE_TOLERANCE = 1e-12
MAX_REFERENCE_VECTOR_SIDE = 64
MAX_REFERENCE_VECTOR_PIXELS = 4096

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_DOCUMENT_KEYS = frozenset(
    {
        "schema_version",
        "contract_id",
        "protocol_id",
        "inputs",
        "metrics",
        "derived_metrics",
        "aggregation",
        "promotion_policy",
        "reference_verification",
        "reference_vectors",
    }
)
_BINDING_KEYS = frozenset(
    {"id", "protocol_id", "path", "sha256", "size_bytes"}
)
_REFERENCE_VECTOR_KEYS = frozenset(
    {"id", "shape", "ground_truth", "prediction", "expected"}
)

EXPECTED_INPUTS = {
    "alpha_rank": 2,
    "alpha_value_domain": [0.0, 1.0],
    "finite_only": True,
    "silent_repair": "forbidden",
    "full_frame_default": True,
    "region": {
        "dtype": "bool",
        "shape": "alpha-shape",
        "minimum_selected_pixels": 1,
    },
}
EXPECTED_METRICS = {
    "sad": {
        "formula_id": "sum-absolute-error",
        "divisor": 1000.0,
    },
    "mse": {
        "formula_id": "mean-squared-error",
        "normalization": "selected-pixel-count",
    },
    "gradient": {
        "formula_id": "sum-squared-gradient-magnitude-error",
        "divisor": GRADIENT_NORMALIZATION,
        "gaussian_sigma": GRADIENT_SIGMA,
        "kernel_truncation_epsilon": GRADIENT_KERNEL_EPSILON,
        "kernel_normalization": "unit-l2",
        "border_extension": "nearest",
        "region_application": "after-full-frame-filtering",
    },
    "connectivity": {
        "formula_id": "alpha-matting-connectivity-error",
        "divisor": 1000.0,
        "threshold_levels": list(CONNECTIVITY_LEVELS),
        "component_connectivity": 4,
        "component_tie_break": "earliest-row-major-pixel",
        "phi_threshold": CONNECTIVITY_PHI_THRESHOLD,
        "region_application": "zero-outside-before-connectivity",
    },
    "opaque_recall": {
        "formula_id": "foreground-decision-recall",
        "ground_truth_minimum": 1.0 - OPAQUE_TOLERANCE,
        "prediction_minimum": FOREGROUND_THRESHOLD,
        "undefined_value": None,
    },
    "empty_scene_false_positive": {
        "formula_id": "foreground-decision-rate-on-background",
        "ground_truth_maximum": OPAQUE_TOLERANCE,
        "prediction_minimum": FOREGROUND_THRESHOLD,
        "undefined_value": None,
    },
}
EXPECTED_DERIVED_METRICS = {
    "empty_scene_mean_absolute_error": {
        "formula_id": "sad-times-divisor-divided-by-pixel-count",
        "sad_multiplier": 1000.0,
    }
}
EXPECTED_AGGREGATION = {
    "case": "one-scalar-per-defined-metric",
    "source_group": "macro-mean-of-case-metrics",
    "overall_gate": "macro-mean-of-exact-tier-source-group-sad-means",
    "category_gate": (
        "macro-mean-of-exact-tier-source-group-sad-means-within-category"
    ),
}
EXPECTED_PROMOTION_POLICY = {
    "automatic_gate_evidence_tiers": sorted(AUTOMATIC_GATE_EVIDENCE_TIERS),
    "required_removal_strength": AUTOMATIC_GATE_REMOVAL_STRENGTH,
    "group_balanced_sad": {
        "candidate_to_baseline_ratio_maximum": GROUP_BALANCED_SAD_RATIO_MAX,
        "denominator_floor": RATIO_DENOMINATOR_FLOOR,
    },
    "exact_tier_category_sad": {
        "candidate_to_baseline_ratio_maximum": CATEGORY_SAD_RATIO_MAX,
        "denominator_floor": RATIO_DENOMINATOR_FLOOR,
    },
    "absolute_guardrails": {
        "opaque_recall_minimum": OPAQUE_RECALL_MINIMUM,
        "empty_scene_false_positive_maximum": EMPTY_FALSE_POSITIVE_MAXIMUM,
        "empty_scene_mean_absolute_error_maximum": (
            EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM
        ),
    },
}
EXPECTED_REFERENCE_VERIFICATION = {
    "absolute_tolerance": REFERENCE_ABSOLUTE_TOLERANCE,
    "relative_tolerance": REFERENCE_RELATIVE_TOLERANCE,
}


class MetricContractError(RuntimeError):
    """Raised when the metric contract identity or semantics do not match."""


@dataclass(frozen=True)
class MetricContractIdentity:
    """The immutable identity recorded by a corpus manifest and quality report."""

    contract_id: str
    protocol_id: str
    path: str
    sha256: str
    size_bytes: int

    def as_dict(self) -> dict[str, str | int]:
        return {
            "id": self.contract_id,
            "protocol_id": self.protocol_id,
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }


def _reject_json_constant(value: str) -> None:
    raise MetricContractError(f"metric contract contains invalid JSON number {value}")


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise MetricContractError(f"duplicate metric-contract JSON key: {key!r}")
        value[key] = item
    return value


def _require_exact_keys(value: dict[str, Any], expected: frozenset[str], label: str) -> None:
    actual = set(value)
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing or unexpected:
        details: list[str] = []
        if missing:
            details.append(f"missing {missing}")
        if unexpected:
            details.append(f"unexpected {unexpected}")
        raise MetricContractError(f"{label} has invalid fields: {', '.join(details)}")


def _require_relative_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise MetricContractError(f"{label} must be a non-empty relative path")
    if "\\" in value or "\x00" in value:
        raise MetricContractError(f"{label} contains an unsafe path character")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise MetricContractError(f"{label} contains an unsafe path component")
    path = PurePosixPath(value)
    if path.is_absolute() or ":" in path.parts[0]:
        raise MetricContractError(f"{label} must be an unqualified relative path")
    return value


def validate_metric_contract_binding(value: Any) -> MetricContractIdentity:
    """Validate the manifest-side identity without opening a file."""

    if not isinstance(value, dict):
        raise MetricContractError("metric_contract must be an object")
    _require_exact_keys(value, _BINDING_KEYS, "metric_contract")
    contract_id = value["id"]
    protocol_id = value["protocol_id"]
    path = _require_relative_path(value["path"], "metric_contract.path")
    sha256 = value["sha256"]
    size_bytes = value["size_bytes"]
    if contract_id != METRIC_CONTRACT_ID:
        raise MetricContractError(
            f"unsupported metric contract id: {contract_id!r}"
        )
    if protocol_id != PROTOCOL_ID:
        raise MetricContractError(
            f"unsupported metric contract protocol: {protocol_id!r}"
        )
    if path != METRIC_CONTRACT_PATH:
        raise MetricContractError(
            f"metric_contract.path must be {METRIC_CONTRACT_PATH!r}"
        )
    if not isinstance(sha256, str) or not _SHA256_PATTERN.fullmatch(sha256):
        raise MetricContractError(
            "metric_contract.sha256 must be a lowercase 64-character SHA-256"
        )
    if sha256 != METRIC_CONTRACT_SHA256:
        raise MetricContractError(
            f"unsupported metric contract SHA-256: {sha256}"
        )
    if (
        not isinstance(size_bytes, int)
        or isinstance(size_bytes, bool)
        or size_bytes <= 0
        or size_bytes > MAX_METRIC_CONTRACT_BYTES
    ):
        raise MetricContractError(
            "metric_contract.size_bytes must be a positive bounded integer"
        )
    if size_bytes != METRIC_CONTRACT_SIZE_BYTES:
        raise MetricContractError(
            f"unsupported metric contract byte size: {size_bytes}"
        )
    return MetricContractIdentity(
        contract_id=contract_id,
        protocol_id=protocol_id,
        path=path,
        sha256=sha256,
        size_bytes=size_bytes,
    )


def _require_static_section(document: dict[str, Any], key: str, expected: Any) -> None:
    if document[key] != expected:
        raise MetricContractError(
            f"metric contract {key} differs from the supported executable semantics"
        )


def _numeric_plane(value: Any, shape: tuple[int, int], label: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != shape[0] * shape[1]:
        raise MetricContractError(
            f"{label} must contain exactly {shape[0] * shape[1]} values"
        )
    for index, item in enumerate(value):
        if (
            not isinstance(item, (int, float))
            or isinstance(item, bool)
            or not math.isfinite(float(item))
            or not 0.0 <= float(item) <= 1.0
        ):
            raise MetricContractError(
                f"{label}[{index}] must be a finite number in [0, 1]"
            )
    return np.asarray(value, dtype=np.float64).reshape(shape)


def validate_metric_contract_document(document: Any) -> None:
    """Validate semantic declarations and execute every pinned reference vector."""

    if not isinstance(document, dict):
        raise MetricContractError("metric contract must be a JSON object")
    _require_exact_keys(document, _DOCUMENT_KEYS, "metric contract")
    if document["schema_version"] != 1:
        raise MetricContractError("metric contract schema_version must be 1")
    if document["contract_id"] != METRIC_CONTRACT_ID:
        raise MetricContractError("metric contract has an unsupported contract_id")
    if document["protocol_id"] != PROTOCOL_ID:
        raise MetricContractError("metric contract has an unsupported protocol_id")
    for key, expected in (
        ("inputs", EXPECTED_INPUTS),
        ("metrics", EXPECTED_METRICS),
        ("derived_metrics", EXPECTED_DERIVED_METRICS),
        ("aggregation", EXPECTED_AGGREGATION),
        ("promotion_policy", EXPECTED_PROMOTION_POLICY),
        ("reference_verification", EXPECTED_REFERENCE_VERIFICATION),
    ):
        _require_static_section(document, key, expected)

    vectors = document["reference_vectors"]
    if not isinstance(vectors, list) or not vectors:
        raise MetricContractError("metric contract reference_vectors must be non-empty")
    seen_ids: set[str] = set()
    for index, value in enumerate(vectors):
        label = f"metric contract reference_vectors[{index}]"
        if not isinstance(value, dict):
            raise MetricContractError(f"{label} must be an object")
        _require_exact_keys(value, _REFERENCE_VECTOR_KEYS, label)
        identifier = value["id"]
        if not isinstance(identifier, str) or not _ID_PATTERN.fullmatch(identifier):
            raise MetricContractError(f"{label}.id must be a lowercase ASCII id")
        if identifier.casefold() in seen_ids:
            raise MetricContractError(f"duplicate reference vector id: {identifier}")
        seen_ids.add(identifier.casefold())
        shape = value["shape"]
        if (
            not isinstance(shape, list)
            or len(shape) != 2
            or any(
                not isinstance(dimension, int)
                or isinstance(dimension, bool)
                or dimension <= 0
                or dimension > MAX_REFERENCE_VECTOR_SIDE
                for dimension in shape
            )
            or shape[0] * shape[1] > MAX_REFERENCE_VECTOR_PIXELS
        ):
            raise MetricContractError(f"{label}.shape exceeds reference-vector limits")
        normalized_shape = (shape[0], shape[1])
        ground_truth = _numeric_plane(
            value["ground_truth"], normalized_shape, f"{label}.ground_truth"
        )
        prediction = _numeric_plane(
            value["prediction"], normalized_shape, f"{label}.prediction"
        )
        expected = value["expected"]
        if not isinstance(expected, dict):
            raise MetricContractError(f"{label}.expected must be an object")
        _require_exact_keys(expected, frozenset(METRIC_NAMES), f"{label}.expected")
        actual = alpha_quality_metrics(ground_truth, prediction)
        for metric in METRIC_NAMES:
            expected_value = expected[metric]
            actual_value = actual[metric]
            if expected_value is None:
                if actual_value is not None:
                    raise MetricContractError(
                        f"reference vector {identifier} metric {metric} expected null, "
                        f"got {actual_value}"
                    )
                continue
            if (
                not isinstance(expected_value, (int, float))
                or isinstance(expected_value, bool)
                or not math.isfinite(float(expected_value))
                or float(expected_value) < 0.0
            ):
                raise MetricContractError(
                    f"{label}.expected.{metric} must be null or a finite non-negative number"
                )
            if actual_value is None or not math.isclose(
                float(actual_value),
                float(expected_value),
                rel_tol=REFERENCE_RELATIVE_TOLERANCE,
                abs_tol=REFERENCE_ABSOLUTE_TOLERANCE,
            ):
                raise MetricContractError(
                    f"reference vector {identifier} metric {metric} expected "
                    f"{expected_value}, got {actual_value}"
                )


def decode_metric_contract(data: bytes, *, label: str) -> dict[str, Any]:
    """Decode strict UTF-8 JSON and validate the complete executable contract."""

    try:
        document = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except UnicodeDecodeError as error:
        raise MetricContractError(f"cannot decode {label} as UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise MetricContractError(f"cannot parse {label}: {error}") from error
    validate_metric_contract_document(document)
    return document


def load_bound_metric_contract(
    manifest_directory: Path, binding: Any
) -> MetricContractIdentity:
    """Resolve, identity-check, parse, and execute one manifest-bound contract."""

    identity = validate_metric_contract_binding(binding)
    root = manifest_directory.resolve()
    candidate = root.joinpath(*PurePosixPath(identity.path).parts)
    current = root
    for part in PurePosixPath(identity.path).parts:
        current /= part
        if current.is_symlink():
            raise MetricContractError(
                f"metric contract path must not use symlinks: {identity.path}"
            )
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
        metadata = candidate.lstat()
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        raise MetricContractError(
            f"cannot resolve metric contract {identity.path}: {error}"
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise MetricContractError("metric contract must be a regular file")
    if metadata.st_size != identity.size_bytes:
        raise MetricContractError(
            f"metric contract size mismatch: expected {identity.size_bytes}, "
            f"got {metadata.st_size}"
        )
    if metadata.st_size > MAX_METRIC_CONTRACT_BYTES:
        raise MetricContractError("metric contract exceeds the byte limit")
    try:
        data = candidate.read_bytes()
    except OSError as error:
        raise MetricContractError(f"cannot read metric contract: {error}") from error
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if actual_sha256 != identity.sha256:
        raise MetricContractError(
            f"metric contract hash mismatch: expected {identity.sha256}, "
            f"got {actual_sha256}"
        )
    document = decode_metric_contract(data, label=f"metric contract {candidate}")
    if (
        document["contract_id"] != identity.contract_id
        or document["protocol_id"] != identity.protocol_id
    ):
        raise MetricContractError(
            "metric contract document identity differs from its manifest binding"
        )
    return identity
