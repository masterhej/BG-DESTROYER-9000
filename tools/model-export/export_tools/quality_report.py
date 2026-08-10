"""Strict, group-balanced quality reports for background-removal candidates.

Prediction indexes point at raw two-dimensional alpha planes. Keeping the interchange
format deliberately small makes every byte auditable and avoids decoder-dependent
normalization in the numerical promotion gate. The evaluator never repairs malformed
predictions: it records a typed error for the affected case, continues with the other
cases, and makes the comparison ``incomplete``.

Only exact procedural and exact recomposited alpha are automatic promotion evidence.
Every other evidence tier remains visible in the report but cannot improve a gate.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Iterable

import numpy as np
from PIL import Image, UnidentifiedImageError

from export_tools.corpus import (
    CorpusError,
    case_provenance_identity,
    load_manifest,
    manifest_summary,
    validate_manifest,
)
from export_tools.golden_metrics import (
    PROTOCOL_ID,
    alpha_quality_metrics,
    validate_alpha,
)
from export_tools.human_review import (
    HumanReviewAttestation,
    HumanReviewError,
    bind_human_review_attestation,
    load_human_review_attestation,
    missing_human_review,
)
from export_tools.metric_contract import (
    AUTOMATIC_GATE_EVIDENCE_TIERS,
    AUTOMATIC_GATE_REMOVAL_STRENGTH,
    CATEGORY_SAD_RATIO_MAX,
    EMPTY_FALSE_POSITIVE_MAXIMUM,
    EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM,
    EXPECTED_AGGREGATION,
    GROUP_BALANCED_SAD_RATIO_MAX,
    METRIC_NAMES,
    OPAQUE_RECALL_MINIMUM,
    RATIO_DENOMINATOR_FLOOR,
)


REPORT_SCHEMA_VERSION = 1
PREDICTION_INDEX_SCHEMA_VERSION = 2
QUALIFICATION_PREDICTION_DTYPE = "uint8"
QUALIFICATION_APPLICATION = "bg-destroyer-9000"
QUALIFICATION_ENGINE = "onnxruntime"
QUALIFICATION_ENGINE_VERSION = "1.28.0"
QUALIFICATION_DEVICE = "cpu"
QUALIFICATION_PREPROCESSING_CONTRACT = "bg-inference-oriented-rgb-v2"
QUALIFICATION_POSTPROCESSING_CONTRACT = "bg-inference-final-alpha-u8-v1"
QUALIFICATION_PIPELINE_CONTRACTS = MappingProxyType(
    {
        "preprocessing": QUALIFICATION_PREPROCESSING_CONTRACT,
        "postprocessing": QUALIFICATION_POSTPROCESSING_CONTRACT,
    }
)
MAX_QUALITY_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_QUALITY_IMAGE_SIDE = 65_535
MAX_QUALITY_IMAGE_PIXELS = 150_000_000

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_INDEX_KEYS = frozenset(
    {
        "schema_version",
        "prediction_set_id",
        "model_id",
        "corpus_id",
        "corpus_manifest_sha256",
        "metric_protocol",
        "provenance",
        "predictions",
    }
)
_PREDICTION_KEYS = frozenset(
    {"case_id", "path", "sha256", "size_bytes", "shape", "dtype"}
)
_PROVENANCE_KEYS = frozenset(
    {"producer", "runner", "model", "inference", "contracts", "numeric_settings"}
)
_PRODUCER_KEYS = frozenset({"application", "version", "revision"})
_RUNNER_KEYS = frozenset(
    {
        "artifact_path",
        "artifact_sha256",
        "artifact_size_bytes",
        "build_manifest_path",
        "build_manifest_sha256",
        "build_manifest_size_bytes",
        "target_triple",
        "build_profile",
        "rustc_version",
    }
)
_MODEL_KEYS = frozenset({"artifact_sha256", "manifest_sha256"})
_INFERENCE_KEYS = frozenset(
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
    }
)
_PROVIDER_OPTION_KEYS = frozenset({"cpu_arena"})
_SESSION_OPTION_KEYS = frozenset(
    {"graph_optimization_level", "intra_threads_policy", "intra_threads"}
)
_RUNTIME_SOURCE_KEYS = frozenset(
    {"binding", "kind", "locator", "revision", "sha256", "build_flags"}
)
_CONTRACT_KEYS = frozenset({"preprocessing", "postprocessing"})
_NUMERIC_SETTING_KEYS = frozenset({"removal_strength"})
_VERSION_PATTERN = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+"
    r"(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?"
    r"(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$"
)
_REVISION_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class QualityReportError(RuntimeError):
    """Raised when a report or prediction-index contract is structurally invalid."""


class _CaseError(RuntimeError):
    def __init__(self, code: str, stage: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "stage": self.stage, "message": str(self)}


@dataclass(frozen=True)
class PredictionIndex:
    """A validated prediction index and the directory anchoring its artifacts."""

    prediction_set_id: str
    model_id: str
    corpus_id: str
    corpus_manifest_sha256: str
    metric_protocol: str
    provenance: dict[str, Any]
    predictions: dict[str, dict[str, Any]]
    artifact_root: Path
    index_sha256: str
    index_size_bytes: int


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise QualityReportError(f"duplicate JSON object key: {key!r}")
        value[key] = item
    return value


def _read_json(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    try:
        data = path.read_bytes()
    except OSError as error:
        raise QualityReportError(f"cannot read {label} {path}: {error}") from error
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QualityReportError(f"cannot parse {label} {path}: {error}") from error
    if not isinstance(value, dict):
        raise QualityReportError(f"{label} must be a JSON object")
    return value, data


def _require_exact_keys(value: dict[str, Any], keys: frozenset[str], label: str) -> None:
    actual = set(value)
    missing = sorted(keys - actual)
    unexpected = sorted(actual - keys)
    if missing or unexpected:
        details: list[str] = []
        if missing:
            details.append(f"missing {missing}")
        if unexpected:
            details.append(f"unexpected {unexpected}")
        raise QualityReportError(f"{label} has invalid fields: {', '.join(details)}")


def _require_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise QualityReportError(
            f"{label} must be lowercase ASCII beginning with a letter or digit"
        )
    return value


def _require_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_PATTERN.fullmatch(value):
        raise QualityReportError(f"{label} must be a lowercase 64-character SHA-256")
    return value


def _require_version(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _VERSION_PATTERN.fullmatch(value):
        raise QualityReportError(f"{label} must be a SemVer version without a v prefix")
    return value


def _require_positive_integer(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise QualityReportError(f"{label} must be a positive integer")
    return value


def _require_text(value: Any, label: str, maximum: int = 16 * 1024) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or "\x00" in value
    ):
        raise QualityReportError(
            f"{label} must be non-empty UTF-8 without NUL bytes"
        )
    return value


def _require_relative_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise QualityReportError(f"{label} must be a non-empty relative path")
    if "\x00" in value:
        raise QualityReportError(f"{label} must not contain a NUL byte")
    if "\\" in value:
        raise QualityReportError(f"{label} must use forward slashes")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise QualityReportError(f"{label} contains an unsafe path component")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise QualityReportError(f"{label} contains an unsafe path component")
    if ":" in path.parts[0]:
        raise QualityReportError(f"{label} must not be drive-qualified")
    return value


def _validate_provenance(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise QualityReportError("provenance must be an object")
    _require_exact_keys(value, _PROVENANCE_KEYS, "provenance")

    producer = value["producer"]
    if not isinstance(producer, dict):
        raise QualityReportError("provenance.producer must be an object")
    _require_exact_keys(producer, _PRODUCER_KEYS, "provenance.producer")
    application = _require_id(
        producer["application"], "provenance.producer.application"
    )
    producer_version = _require_version(
        producer["version"], "provenance.producer.version"
    )
    revision = producer["revision"]
    if not isinstance(revision, str) or not _REVISION_PATTERN.fullmatch(revision):
        raise QualityReportError(
            "provenance.producer.revision must be a lowercase 40- or 64-character "
            "immutable revision hash"
        )

    runner = value["runner"]
    if not isinstance(runner, dict):
        raise QualityReportError("provenance.runner must be an object")
    _require_exact_keys(runner, _RUNNER_KEYS, "provenance.runner")
    artifact_path = _require_relative_path(
        runner["artifact_path"], "provenance.runner.artifact_path"
    )
    build_manifest_path = _require_relative_path(
        runner["build_manifest_path"],
        "provenance.runner.build_manifest_path",
    )
    if artifact_path.casefold() == build_manifest_path.casefold():
        raise QualityReportError("runner artifact paths must be distinct")
    runner_artifact_sha256 = _require_sha256(
        runner["artifact_sha256"], "provenance.runner.artifact_sha256"
    )
    runner_artifact_size = _require_positive_integer(
        runner["artifact_size_bytes"], "provenance.runner.artifact_size_bytes"
    )
    if runner_artifact_size > 1024 * 1024 * 1024:
        raise QualityReportError("runner artifact exceeds the 1 GiB evidence limit")
    build_manifest_sha256 = _require_sha256(
        runner["build_manifest_sha256"],
        "provenance.runner.build_manifest_sha256",
    )
    build_manifest_size = _require_positive_integer(
        runner["build_manifest_size_bytes"],
        "provenance.runner.build_manifest_size_bytes",
    )
    if build_manifest_size > 1024 * 1024:
        raise QualityReportError("runner build manifest exceeds the 1 MiB limit")
    target_triple = _require_text(
        runner["target_triple"], "provenance.runner.target_triple", 256
    )
    build_profile = _require_text(
        runner["build_profile"], "provenance.runner.build_profile", 64
    )
    rustc_version = _require_text(
        runner["rustc_version"], "provenance.runner.rustc_version", 1024
    )

    model = value["model"]
    if not isinstance(model, dict):
        raise QualityReportError("provenance.model must be an object")
    _require_exact_keys(model, _MODEL_KEYS, "provenance.model")
    artifact_sha256 = _require_sha256(
        model["artifact_sha256"], "provenance.model.artifact_sha256"
    )
    manifest_sha256 = _require_sha256(
        model["manifest_sha256"], "provenance.model.manifest_sha256"
    )

    inference = value["inference"]
    if not isinstance(inference, dict):
        raise QualityReportError("provenance.inference must be an object")
    _require_exact_keys(inference, _INFERENCE_KEYS, "provenance.inference")
    engine = _require_id(inference["engine"], "provenance.inference.engine")
    engine_version = _require_version(
        inference["version"], "provenance.inference.version"
    )
    device = _require_id(inference["device"], "provenance.inference.device")
    queried_build_info = _require_text(
        inference["queried_build_info"],
        "provenance.inference.queried_build_info",
    )
    rust_binding = _require_id(
        inference["rust_binding"], "provenance.inference.rust_binding"
    )
    rust_binding_version = _require_version(
        inference["rust_binding_version"],
        "provenance.inference.rust_binding_version",
    )
    api_version = _require_positive_integer(
        inference["api_version"], "provenance.inference.api_version"
    )
    linkage = _require_id(inference["linkage"], "provenance.inference.linkage")
    execution_provider = _require_text(
        inference["execution_provider"],
        "provenance.inference.execution_provider",
        256,
    )
    device_selection = _require_id(
        inference["device_selection"], "provenance.inference.device_selection"
    )
    expected_identity = {
        "engine": QUALIFICATION_ENGINE,
        "version": QUALIFICATION_ENGINE_VERSION,
        "device": QUALIFICATION_DEVICE,
        "rust_binding": "ort",
        "rust_binding_version": "2.0.0-rc.13",
        "api_version": 27,
        "execution_provider": "CPUExecutionProvider",
        "device_selection": "explicit-ort-cpu-ep-device",
    }
    observed_identity = {
        "engine": engine,
        "version": engine_version,
        "device": device,
        "rust_binding": rust_binding,
        "rust_binding_version": rust_binding_version,
        "api_version": api_version,
        "execution_provider": execution_provider,
        "device_selection": device_selection,
    }
    if observed_identity != expected_identity:
        raise QualityReportError(
            f"provenance.inference must identify {expected_identity}"
        )
    provider_options = inference["provider_options"]
    if not isinstance(provider_options, dict):
        raise QualityReportError("provenance.inference.provider_options must be an object")
    _require_exact_keys(
        provider_options,
        _PROVIDER_OPTION_KEYS,
        "provenance.inference.provider_options",
    )
    if provider_options["cpu_arena"] is not True:
        raise QualityReportError("qualification CPU arena must be enabled")
    session_options = inference["session_options"]
    if not isinstance(session_options, dict):
        raise QualityReportError("provenance.inference.session_options must be an object")
    _require_exact_keys(
        session_options,
        _SESSION_OPTION_KEYS,
        "provenance.inference.session_options",
    )
    intra_threads = _require_positive_integer(
        session_options["intra_threads"],
        "provenance.inference.session_options.intra_threads",
    )
    if (
        session_options["graph_optimization_level"] != "level3"
        or session_options["intra_threads_policy"]
        != "logical-cpus-minus-one-clamped-1-8"
        or intra_threads > 8
    ):
        raise QualityReportError("qualification session options are invalid")
    source = inference["source"]
    if not isinstance(source, dict):
        raise QualityReportError("provenance.inference.source must be an object")
    _require_exact_keys(
        source, _RUNTIME_SOURCE_KEYS, "provenance.inference.source"
    )
    source_binding = source["binding"]
    if source_binding == "unbound-development":
        if linkage != "unrecorded-development" or any(
            source[key] is not None
            for key in ("kind", "locator", "revision", "sha256", "build_flags")
        ):
            raise QualityReportError("unbound runtime source metadata is inconsistent")
        normalized_source = {
            "binding": source_binding,
            "kind": None,
            "locator": None,
            "revision": None,
            "sha256": None,
            "build_flags": None,
        }
    elif source_binding == "embedded-build-metadata":
        if linkage != "static":
            raise QualityReportError(
                "bound qualification evidence requires a statically linked runtime"
            )
        source_kind = _require_id(source["kind"], "provenance.inference.source.kind")
        source_locator = _require_text(
            source["locator"], "provenance.inference.source.locator", 4096
        )
        source_revision = source["revision"]
        if not isinstance(source_revision, str) or not _REVISION_PATTERN.fullmatch(
            source_revision
        ):
            raise QualityReportError("runtime source revision must be immutable hex")
        source_sha256 = _require_sha256(
            source["sha256"], "provenance.inference.source.sha256"
        )
        build_flags = _require_text(
            source["build_flags"], "provenance.inference.source.build_flags"
        )
        queried_commit = next(
            (
                item.strip().removeprefix("git-commit-id=")
                for item in queried_build_info.split(",")
                if item.strip().startswith("git-commit-id=")
            ),
            None,
        )
        if (
            queried_commit is None
            or len(queried_commit) < 7
            or any(character not in "0123456789abcdef" for character in queried_commit)
            or not source_revision.startswith(queried_commit)
        ):
            raise QualityReportError(
                "runtime source revision contradicts queried build information"
            )
        normalized_source = {
            "binding": source_binding,
            "kind": source_kind,
            "locator": source_locator,
            "revision": source_revision,
            "sha256": source_sha256,
            "build_flags": build_flags,
        }
    else:
        raise QualityReportError("runtime source binding is invalid")

    contracts = value["contracts"]
    if not isinstance(contracts, dict):
        raise QualityReportError("provenance.contracts must be an object")
    _require_exact_keys(contracts, _CONTRACT_KEYS, "provenance.contracts")
    preprocessing = _require_id(
        contracts["preprocessing"], "provenance.contracts.preprocessing"
    )
    postprocessing = _require_id(
        contracts["postprocessing"], "provenance.contracts.postprocessing"
    )
    validated_contracts = {
        "preprocessing": preprocessing,
        "postprocessing": postprocessing,
    }
    if validated_contracts != QUALIFICATION_PIPELINE_CONTRACTS:
        raise QualityReportError(
            "provenance.contracts must identify the exact production qualification "
            f"pipeline {dict(QUALIFICATION_PIPELINE_CONTRACTS)}"
        )

    numeric_settings = value["numeric_settings"]
    if not isinstance(numeric_settings, dict):
        raise QualityReportError("provenance.numeric_settings must be an object")
    _require_exact_keys(
        numeric_settings, _NUMERIC_SETTING_KEYS, "provenance.numeric_settings"
    )
    strength = numeric_settings["removal_strength"]
    if (
        not isinstance(strength, int)
        or isinstance(strength, bool)
        or strength < 0
        or strength > 100
    ):
        raise QualityReportError(
            "provenance.numeric_settings.removal_strength must be an integer from 0 "
            "through 100"
        )

    # Return a fresh, normalized tree so a caller cannot mutate the report contract via
    # the dictionary that was originally decoded from JSON.
    return {
        "producer": {
            "application": application,
            "version": producer_version,
            "revision": revision,
        },
        "runner": {
            "artifact_path": artifact_path,
            "artifact_sha256": runner_artifact_sha256,
            "artifact_size_bytes": runner_artifact_size,
            "build_manifest_path": build_manifest_path,
            "build_manifest_sha256": build_manifest_sha256,
            "build_manifest_size_bytes": build_manifest_size,
            "target_triple": target_triple,
            "build_profile": build_profile,
            "rustc_version": rustc_version,
        },
        "model": {
            "artifact_sha256": artifact_sha256,
            "manifest_sha256": manifest_sha256,
        },
        "inference": {
            **observed_identity,
            "queried_build_info": queried_build_info,
            "linkage": linkage,
            "provider_options": {"cpu_arena": True},
            "session_options": {
                "graph_optimization_level": "level3",
                "intra_threads_policy": "logical-cpus-minus-one-clamped-1-8",
                "intra_threads": intra_threads,
            },
            "source": normalized_source,
        },
        "contracts": validated_contracts,
        "numeric_settings": {"removal_strength": strength},
    }


def _validate_prediction_index(value: dict[str, Any], artifact_root: Path) -> PredictionIndex:
    _require_exact_keys(value, _INDEX_KEYS, "prediction index")
    if (
        not isinstance(value["schema_version"], int)
        or isinstance(value["schema_version"], bool)
        or value["schema_version"] != PREDICTION_INDEX_SCHEMA_VERSION
    ):
        raise QualityReportError(
            f"prediction index schema_version must be {PREDICTION_INDEX_SCHEMA_VERSION}"
        )
    prediction_set_id = _require_id(value["prediction_set_id"], "prediction_set_id")
    model_id = _require_id(value["model_id"], "model_id")
    corpus_id = _require_id(value["corpus_id"], "corpus_id")
    corpus_manifest_sha256 = _require_sha256(
        value["corpus_manifest_sha256"], "corpus_manifest_sha256"
    )
    metric_protocol = _require_id(value["metric_protocol"], "metric_protocol")
    provenance = _validate_provenance(value["provenance"])
    rows = value["predictions"]
    if not isinstance(rows, list) or not rows:
        raise QualityReportError("predictions must be a non-empty array")

    predictions: dict[str, dict[str, Any]] = {}
    casefolded_ids: set[str] = set()
    casefolded_paths: set[str] = {
        provenance["runner"]["artifact_path"].casefold(),
        provenance["runner"]["build_manifest_path"].casefold(),
    }
    for index, raw in enumerate(rows):
        label = f"predictions[{index}]"
        if not isinstance(raw, dict):
            raise QualityReportError(f"{label} must be an object")
        _require_exact_keys(raw, _PREDICTION_KEYS, label)
        case_id = _require_id(raw["case_id"], f"{label}.case_id")
        if case_id in predictions or case_id.casefold() in casefolded_ids:
            raise QualityReportError(f"duplicate prediction case_id: {case_id}")
        casefolded_ids.add(case_id.casefold())
        relative_path = _require_relative_path(raw["path"], f"{label}.path")
        if relative_path.casefold() in casefolded_paths:
            raise QualityReportError(
                f"prediction artifacts must not reuse a path: {relative_path}"
            )
        casefolded_paths.add(relative_path.casefold())
        sha256 = _require_sha256(raw["sha256"], f"{label}.sha256")
        size_bytes = _require_positive_integer(
            raw["size_bytes"], f"{label}.size_bytes"
        )
        if size_bytes > MAX_QUALITY_ARTIFACT_BYTES:
            raise QualityReportError(
                f"{label}.size_bytes exceeds the quality artifact limit"
            )
        shape = raw["shape"]
        if (
            not isinstance(shape, list)
            or len(shape) != 2
            or any(
                not isinstance(dimension, int)
                or isinstance(dimension, bool)
                or dimension <= 0
                for dimension in shape
            )
        ):
            raise QualityReportError(f"{label}.shape must be [height, width]")
        if (
            shape[0] > MAX_QUALITY_IMAGE_SIDE
            or shape[1] > MAX_QUALITY_IMAGE_SIDE
            or shape[0] * shape[1] > MAX_QUALITY_IMAGE_PIXELS
        ):
            raise QualityReportError(f"{label}.shape exceeds quality image limits")
        dtype = raw["dtype"]
        if dtype != QUALIFICATION_PREDICTION_DTYPE:
            raise QualityReportError(
                f"{label}.dtype must be {QUALIFICATION_PREDICTION_DTYPE} for the "
                f"{QUALIFICATION_POSTPROCESSING_CONTRACT} production contract"
            )
        predictions[case_id] = {
            "case_id": case_id,
            "path": relative_path,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "shape": [shape[0], shape[1]],
            "dtype": dtype,
        }

    # These are populated by ``load_prediction_index`` after the index bytes are known.
    return PredictionIndex(
        prediction_set_id=prediction_set_id,
        model_id=model_id,
        corpus_id=corpus_id,
        corpus_manifest_sha256=corpus_manifest_sha256,
        metric_protocol=metric_protocol,
        provenance=provenance,
        predictions=predictions,
        artifact_root=artifact_root.resolve(),
        index_sha256="",
        index_size_bytes=0,
    )


def load_prediction_index(path: Path) -> PredictionIndex:
    """Read and strictly validate a local prediction index.

    Artifact paths are anchored to the index file's directory. They are not opened
    until case evaluation so one bad artifact cannot stop the remaining cases.
    """

    resolved = path.expanduser().resolve()
    value, data = _read_json(resolved, "prediction index")
    parsed = _validate_prediction_index(value, resolved.parent)
    _validate_retained_runner_evidence(parsed.artifact_root, parsed.provenance)
    return PredictionIndex(
        prediction_set_id=parsed.prediction_set_id,
        model_id=parsed.model_id,
        corpus_id=parsed.corpus_id,
        corpus_manifest_sha256=parsed.corpus_manifest_sha256,
        metric_protocol=parsed.metric_protocol,
        provenance=parsed.provenance,
        predictions=parsed.predictions,
        artifact_root=parsed.artifact_root,
        index_sha256=hashlib.sha256(data).hexdigest(),
        index_size_bytes=len(data),
    )


def load_corpus_manifest(path: Path) -> tuple[dict[str, Any], str]:
    """Load normalized content-addressed catalogs and hash the root manifest."""

    resolved = path.expanduser().resolve()
    try:
        root_bytes = resolved.read_bytes()
        manifest = load_manifest(resolved)
    except OSError as error:
        raise QualityReportError(f"cannot read corpus manifest {resolved}: {error}") from error
    except CorpusError as error:
        raise QualityReportError(f"invalid corpus manifest: {error}") from error
    if manifest["metric_protocol"] != PROTOCOL_ID:
        raise QualityReportError(
            f"unsupported metric protocol: {manifest['metric_protocol']!r}"
        )
    return manifest, hashlib.sha256(root_bytes).hexdigest()


def _checked_artifact_path(root: Path, relative: str, stage: str) -> Path:
    try:
        safe = _require_relative_path(relative, f"{stage} path")
    except QualityReportError as error:
        raise _CaseError(f"{stage}-unsafe-path", stage, str(error)) from error
    try:
        root = root.resolve()
        candidate = root.joinpath(*PurePosixPath(safe).parts)
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as error:
        raise _CaseError(
            f"{stage}-unsafe-path", stage, f"cannot resolve artifact path: {error}"
        ) from error
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise _CaseError(
            f"{stage}-unsafe-path", stage, "artifact path escapes its declared root"
        ) from error

    current = root
    for part in PurePosixPath(safe).parts:
        current = current / part
        if current.is_symlink():
            raise _CaseError(
                f"{stage}-unsafe-path",
                stage,
                "artifact paths must not traverse symbolic links",
            )
    return candidate


def _read_artifact(
    root: Path,
    spec: dict[str, Any],
    *,
    stage: str,
) -> bytes:
    path = _checked_artifact_path(root, spec["path"], stage)
    try:
        metadata = path.lstat()
    except FileNotFoundError as error:
        raise _CaseError(
            f"{stage}-missing", stage, f"missing artifact {spec['path']}"
        ) from error
    except OSError as error:
        raise _CaseError(
            f"{stage}-read-error", stage, f"cannot stat artifact: {error}"
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise _CaseError(
            f"{stage}-not-regular", stage, "artifact must be a regular file"
        )
    if metadata.st_size != spec["size_bytes"]:
        raise _CaseError(
            f"{stage}-size-mismatch",
            stage,
            f"declared {spec['size_bytes']} bytes but stat found {metadata.st_size}",
        )
    if metadata.st_size > MAX_QUALITY_ARTIFACT_BYTES:
        raise _CaseError(
            f"{stage}-too-large", stage, "artifact exceeds the quality byte limit"
        )
    data = bytearray()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(256 * 1024):
                if len(data) + len(chunk) > spec["size_bytes"]:
                    raise _CaseError(
                        f"{stage}-size-mismatch",
                        stage,
                        "artifact grew beyond its declared size while it was read",
                    )
                data.extend(chunk)
    except OSError as error:
        raise _CaseError(
            f"{stage}-read-error", stage, f"cannot read artifact: {error}"
        ) from error
    if len(data) != spec["size_bytes"]:
        raise _CaseError(
            f"{stage}-size-mismatch",
            stage,
            "artifact changed while it was read",
        )
    actual_hash = hashlib.sha256(data).hexdigest()
    if actual_hash != spec["sha256"]:
        raise _CaseError(
            f"{stage}-hash-mismatch",
            stage,
            f"SHA-256 mismatch for {spec['path']}",
        )
    return bytes(data)


def _verify_artifact_identity(
    root: Path,
    spec: dict[str, Any],
    *,
    stage: str,
    maximum: int,
) -> None:
    path = _checked_artifact_path(root, spec["path"], stage)
    try:
        metadata = path.lstat()
    except OSError as error:
        raise _CaseError(
            f"{stage}-read-error", stage, f"cannot stat artifact: {error}"
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise _CaseError(f"{stage}-not-regular", stage, "artifact must be regular")
    if metadata.st_size != spec["size_bytes"] or metadata.st_size > maximum:
        raise _CaseError(
            f"{stage}-size-mismatch",
            stage,
            "artifact size differs from its bounded identity",
        )
    digest = hashlib.sha256()
    observed = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                observed += len(chunk)
                if observed > spec["size_bytes"]:
                    raise _CaseError(
                        f"{stage}-size-mismatch",
                        stage,
                        "artifact grew while it was read",
                    )
                digest.update(chunk)
    except OSError as error:
        raise _CaseError(
            f"{stage}-read-error", stage, f"cannot read artifact: {error}"
        ) from error
    if observed != spec["size_bytes"] or digest.hexdigest() != spec["sha256"]:
        raise _CaseError(
            f"{stage}-identity-mismatch",
            stage,
            "artifact bytes differ from their declared identity",
        )


def _validate_retained_runner_evidence(
    artifact_root: Path, provenance: dict[str, Any]
) -> None:
    runner = provenance["runner"]
    runner_spec = {
        "path": runner["artifact_path"],
        "sha256": runner["artifact_sha256"],
        "size_bytes": runner["artifact_size_bytes"],
    }
    manifest_spec = {
        "path": runner["build_manifest_path"],
        "sha256": runner["build_manifest_sha256"],
        "size_bytes": runner["build_manifest_size_bytes"],
    }
    try:
        _verify_artifact_identity(
            artifact_root,
            runner_spec,
            stage="runner-artifact",
            maximum=1024 * 1024 * 1024,
        )
        manifest_bytes = _read_artifact(
            artifact_root, manifest_spec, stage="runner-build-manifest"
        )
    except _CaseError as error:
        raise QualityReportError(f"invalid retained runner evidence: {error}") from error
    try:
        manifest = json.loads(
            manifest_bytes.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QualityReportError(
            f"cannot parse retained runner build manifest: {error}"
        ) from error
    if not isinstance(manifest, dict):
        raise QualityReportError("retained runner build manifest must be an object")
    _require_exact_keys(
        manifest,
        frozenset({"schema_version", "application", "runner", "runtime"}),
        "retained runner build manifest",
    )
    if manifest["schema_version"] != 1:
        raise QualityReportError("runner build manifest schema_version must be 1")
    producer = provenance["producer"]
    if manifest["application"] != producer["application"]:
        raise QualityReportError("runner build manifest application is inconsistent")
    build_runner = manifest["runner"]
    if not isinstance(build_runner, dict):
        raise QualityReportError("runner build manifest runner must be an object")
    _require_exact_keys(
        build_runner,
        frozenset(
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
            }
        ),
        "retained runner build manifest runner",
    )
    expected_revision_binding = (
        "unbound-development"
        if producer["revision"] == "0" * 40
        else "embedded-build-revision"
    )
    expected_runner = {
        "crate_name": "bg-qualification",
        "version": producer["version"],
        "revision": producer["revision"],
        "revision_binding": expected_revision_binding,
        "target_triple": runner["target_triple"],
        "build_profile": runner["build_profile"],
        "rustc_version": runner["rustc_version"],
        "artifact_sha256": runner["artifact_sha256"],
        "artifact_size_bytes": runner["artifact_size_bytes"],
    }
    if build_runner != expected_runner:
        raise QualityReportError(
            "retained runner build manifest contradicts prediction provenance"
        )
    if manifest["runtime"] != provenance["inference"]:
        raise QualityReportError(
            "retained runtime build manifest contradicts prediction provenance"
        )


def _load_ground_truth(
    cache_root: Path, alpha_artifact: dict[str, Any]
) -> np.ndarray:
    spec = {
        "path": alpha_artifact["cache_path"],
        "sha256": alpha_artifact["sha256"],
        "size_bytes": alpha_artifact["size_bytes"],
    }
    data = _read_artifact(cache_root, spec, stage="ground-truth")
    try:
        with Image.open(io.BytesIO(data)) as image:
            orientation = int(image.getexif().get(274, 1))
            image.load()
            if image.mode != "L":
                raise _CaseError(
                    "ground-truth-mode-mismatch",
                    "ground-truth",
                    f"expected grayscale L alpha, got {image.mode}",
                )
            expected_size = (alpha_artifact["width"], alpha_artifact["height"])
            if image.size != expected_size:
                raise _CaseError(
                    "ground-truth-shape-mismatch",
                    "ground-truth",
                    f"expected {expected_size[1]}x{expected_size[0]}, "
                    f"got {image.height}x{image.width}",
                )
            if orientation != alpha_artifact["exif_orientation"]:
                raise _CaseError(
                    "ground-truth-orientation-mismatch",
                    "ground-truth",
                    f"expected EXIF orientation {alpha_artifact['exif_orientation']}, "
                    f"got {orientation}",
                )
            alpha = np.asarray(image, dtype=np.float32) / np.float32(255.0)
    except _CaseError:
        raise
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise _CaseError(
            "ground-truth-decode-error",
            "ground-truth",
            f"cannot decode alpha artifact: {error}",
        ) from error
    return alpha


def _load_prediction(
    prediction_index: PredictionIndex,
    spec: dict[str, Any],
    expected_shape: tuple[int, int],
) -> np.ndarray:
    declared_shape = (spec["shape"][0], spec["shape"][1])
    if declared_shape != expected_shape:
        raise _CaseError(
            "prediction-shape-mismatch",
            "prediction",
            f"declared shape {declared_shape} does not match corpus {expected_shape}",
        )
    expected_bytes = math.prod(declared_shape)
    if spec["size_bytes"] != expected_bytes:
        raise _CaseError(
            "prediction-byte-count-mismatch",
            "prediction",
            f"{spec['dtype']} shape {declared_shape} requires {expected_bytes} bytes, "
            f"not {spec['size_bytes']}",
        )
    data = _read_artifact(
        prediction_index.artifact_root, spec, stage="prediction"
    )
    try:
        alpha = (
            np.frombuffer(data, dtype=np.uint8)
            .reshape(declared_shape)
            .astype(np.float32)
            / np.float32(255.0)
        )
    except (TypeError, ValueError) as error:
        raise _CaseError(
            "prediction-decode-error",
            "prediction",
            f"cannot decode raw alpha plane: {error}",
        ) from error
    try:
        validate_alpha(alpha, name="prediction")
    except (TypeError, ValueError) as error:
        raise _CaseError(
            "prediction-alpha-invalid", "prediction", str(error)
        ) from error
    return alpha


def _case_identity(case: dict[str, Any]) -> dict[str, Any]:
    evidence_tier = case["evidence_tier"]
    return {
        "case_id": case["id"],
        "source_group": case["source_group"],
        "primary_category": case["primary_category"],
        "evidence_tier": evidence_tier,
        "automatic_gate_eligible": evidence_tier
        in AUTOMATIC_GATE_EVIDENCE_TIERS,
    }


def _error_case(case: dict[str, Any], error: _CaseError) -> dict[str, Any]:
    return {
        **_case_identity(case),
        "status": "error",
        "error": error.as_dict(),
    }


def _unexpected_case(case_id: str) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "source_group": None,
        "primary_category": None,
        "evidence_tier": None,
        "automatic_gate_eligible": False,
        "status": "error",
        "error": {
            "code": "prediction-unknown-case",
            "stage": "prediction-index",
            "message": "prediction case_id is absent from the corpus manifest",
        },
    }


def _mean_metrics(cases: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(cases)
    metrics: dict[str, float | None] = {}
    defined: dict[str, int] = {}
    for metric in METRIC_NAMES:
        values = [
            float(case["metrics"][metric])
            for case in rows
            if case["metrics"][metric] is not None
        ]
        defined[metric] = len(values)
        metrics[metric] = math.fsum(values) / len(values) if values else None
    return {"case_count": len(rows), "metrics": metrics, "defined_cases": defined}


def _group_aggregate(
    cases: list[dict[str, Any]], key: str
) -> dict[str, dict[str, Any]]:
    values = sorted({str(case[key]) for case in cases})
    return {
        value: _mean_metrics(case for case in cases if case[key] == value)
        for value in values
    }


def _aggregates(evaluated_cases: list[dict[str, Any]]) -> dict[str, Any]:
    automatic = [
        case for case in evaluated_cases if case["automatic_gate_eligible"]
    ]
    reported_only = [
        case for case in evaluated_cases if not case["automatic_gate_eligible"]
    ]
    return {
        "all_cases": _mean_metrics(evaluated_cases),
        "source_group": _group_aggregate(evaluated_cases, "source_group"),
        "primary_category": _group_aggregate(
            evaluated_cases, "primary_category"
        ),
        "evidence_tier": _group_aggregate(evaluated_cases, "evidence_tier"),
        "promotion_partitions": {
            "automatic_numeric": {
                "evidence_tiers": sorted(AUTOMATIC_GATE_EVIDENCE_TIERS),
                **_mean_metrics(automatic),
            },
            "reported_only": {
                "evidence_tiers": sorted(
                    {case["evidence_tier"] for case in reported_only}
                ),
                **_mean_metrics(reported_only),
            },
        },
    }


def _finish_run(
    prediction_index: PredictionIndex,
    case_results: list[dict[str, Any]],
    expected_cases: int,
) -> dict[str, Any]:
    case_results.sort(key=lambda result: result["case_id"])
    evaluated = [result for result in case_results if result["status"] == "evaluated"]
    errors = [result for result in case_results if result["status"] == "error"]
    complete = not errors and len(evaluated) == expected_cases
    return {
        "prediction_set_id": prediction_index.prediction_set_id,
        "model_id": prediction_index.model_id,
        "provenance": prediction_index.provenance,
        "prediction_index": {
            "sha256": prediction_index.index_sha256,
            "size_bytes": prediction_index.index_size_bytes,
        },
        "evaluation_status": "complete" if complete else "incomplete",
        "counts": {
            "expected_cases": expected_cases,
            "indexed_predictions": len(prediction_index.predictions),
            "evaluated_cases": len(evaluated),
            "case_errors": len(errors),
        },
        "cases": case_results,
        "aggregates": _aggregates(evaluated),
    }


def _evaluate_prediction_sets(
    manifest: dict[str, Any],
    cache_root: Path,
    prediction_indexes: list[PredictionIndex],
) -> list[dict[str, Any]]:
    artifacts = {artifact["id"]: artifact for artifact in manifest["artifacts"]}
    cases = manifest["cases"]
    manifest_case_ids = {case["id"] for case in cases}
    results: list[list[dict[str, Any]]] = [[] for _ in prediction_indexes]

    for run_results, prediction_index in zip(
        results, prediction_indexes, strict=True
    ):
        for unknown in sorted(set(prediction_index.predictions) - manifest_case_ids):
            run_results.append(_unexpected_case(unknown))

    for case in cases:
        case_id = case["id"]
        alpha_artifact = artifacts[case["alpha"]]
        expected_shape = (alpha_artifact["height"], alpha_artifact["width"])
        try:
            ground_truth = _load_ground_truth(cache_root, alpha_artifact)
        except _CaseError as error:
            for run_results in results:
                run_results.append(_error_case(case, error))
            continue

        for run_results, prediction_index in zip(
            results, prediction_indexes, strict=True
        ):
            prediction_spec = prediction_index.predictions.get(case_id)
            if prediction_spec is None:
                run_results.append(
                    _error_case(
                        case,
                        _CaseError(
                            "prediction-missing",
                            "prediction-index",
                            "prediction index has no entry for this corpus case",
                        ),
                    )
                )
                continue
            try:
                prediction = _load_prediction(
                    prediction_index, prediction_spec, expected_shape
                )
                metrics = alpha_quality_metrics(ground_truth, prediction)
            except _CaseError as error:
                run_results.append(_error_case(case, error))
            except (TypeError, ValueError, FloatingPointError) as error:
                run_results.append(
                    _error_case(
                        case,
                        _CaseError(
                            "metric-input-invalid",
                            "metrics",
                            str(error),
                        ),
                    )
                )
            else:
                run_results.append(
                    {
                        **_case_identity(case),
                        "status": "evaluated",
                        "prediction": {
                            "path": prediction_spec["path"],
                            "sha256": prediction_spec["sha256"],
                            "size_bytes": prediction_spec["size_bytes"],
                            "shape": prediction_spec["shape"],
                            "dtype": prediction_spec["dtype"],
                        },
                        "metrics": metrics,
                    }
                )

    return [
        _finish_run(prediction_index, run_results, len(cases))
        for prediction_index, run_results in zip(
            prediction_indexes, results, strict=True
        )
    ]


def _successful_cases(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        case["case_id"]: case
        for case in run["cases"]
        if case["status"] == "evaluated"
    }


def _sad_mean(case_ids: Iterable[str], cases: dict[str, dict[str, Any]]) -> float:
    values = [float(cases[case_id]["metrics"]["sad"]) for case_id in case_ids]
    return math.fsum(values) / len(values)


def _comparison(
    manifest: dict[str, Any],
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    corpus_release_eligible: bool,
) -> dict[str, Any]:
    exact_cases = {
        case["id"]: case
        for case in manifest["cases"]
        if case["evidence_tier"] in AUTOMATIC_GATE_EVIDENCE_TIERS
    }
    quality_requirements = manifest["quality_gate_requirements"]
    artifacts = {artifact["id"]: artifact for artifact in manifest["artifacts"]}
    required_exact_categories = set(
        quality_requirements["required_exact_categories"]
    )
    represented_exact_categories = {
        case["primary_category"] for case in exact_cases.values()
    }
    missing_exact_categories = sorted(
        required_exact_categories.difference(represented_exact_categories)
    )
    exact_recomposited_cases = [
        case
        for case in exact_cases.values()
        if case["evidence_tier"] == "exact-recomposited-alpha"
    ]
    exact_recomposited_identities = {
        case_provenance_identity(case, artifacts)
        for case in exact_recomposited_cases
    }
    exact_recomposited_identities.discard(None)
    exact_recomposited_groups = sorted(
        {case["source_group"] for case in exact_recomposited_cases}
    )
    required_recomposited_groups = quality_requirements[
        "minimum_exact_recomposited_source_groups"
    ]
    exact_evidence_coverage_eligible = (
        not missing_exact_categories
        and len(exact_recomposited_identities) >= required_recomposited_groups
    )
    baseline_cases = _successful_cases(baseline)
    candidate_cases = _successful_cases(candidate)
    paired_ids = sorted(set(exact_cases) & set(baseline_cases) & set(candidate_cases))
    evidence_complete = (
        baseline["evaluation_status"] == "complete"
        and candidate["evaluation_status"] == "complete"
        and len(paired_ids) == len(exact_cases)
    )
    baseline_strength = baseline["provenance"]["numeric_settings"][
        "removal_strength"
    ]
    candidate_strength = candidate["provenance"]["numeric_settings"][
        "removal_strength"
    ]
    strength_eligible = (
        baseline_strength == AUTOMATIC_GATE_REMOVAL_STRENGTH
        and candidate_strength == AUTOMATIC_GATE_REMOVAL_STRENGTH
    )
    promotion_complete = (
        evidence_complete
        and strength_eligible
        and exact_evidence_coverage_eligible
        and corpus_release_eligible
    )

    source_groups = sorted(
        {exact_cases[case_id]["source_group"] for case_id in paired_ids}
    )
    group_rows: dict[str, dict[str, Any]] = {}
    baseline_group_sad: list[float] = []
    candidate_group_sad: list[float] = []
    for group in source_groups:
        group_case_ids = [
            case_id
            for case_id in paired_ids
            if exact_cases[case_id]["source_group"] == group
        ]
        baseline_sad = _sad_mean(group_case_ids, baseline_cases)
        candidate_sad = _sad_mean(group_case_ids, candidate_cases)
        baseline_group_sad.append(baseline_sad)
        candidate_group_sad.append(candidate_sad)
        group_rows[group] = {
            "paired_cases": len(group_case_ids),
            "baseline_sad": baseline_sad,
            "candidate_sad": candidate_sad,
        }

    if source_groups:
        baseline_balanced = math.fsum(baseline_group_sad) / len(
            baseline_group_sad
        )
        candidate_balanced = math.fsum(candidate_group_sad) / len(
            candidate_group_sad
        )
        denominator = max(baseline_balanced, RATIO_DENOMINATOR_FLOOR)
        ratio = candidate_balanced / denominator
        threshold = GROUP_BALANCED_SAD_RATIO_MAX * denominator
        observed_improvement_pass = candidate_balanced <= threshold
    else:
        baseline_balanced = None
        candidate_balanced = None
        ratio = None
        threshold = None
        observed_improvement_pass = None

    improvement_status = (
        "incomplete"
        if not promotion_complete or observed_improvement_pass is None
        else "passed"
        if observed_improvement_pass
        else "failed"
    )
    improvement_gate = {
        "status": improvement_status,
        "maximum_ratio": GROUP_BALANCED_SAD_RATIO_MAX,
        "denominator_floor": RATIO_DENOMINATOR_FLOOR,
        "source_group_count": len(source_groups),
        "baseline_group_balanced_sad": baseline_balanced,
        "candidate_group_balanced_sad": candidate_balanced,
        "candidate_to_baseline_ratio": ratio,
        "candidate_sad_threshold": threshold,
        "observed_passed": observed_improvement_pass,
        "source_groups": group_rows,
    }

    category_rows: dict[str, dict[str, Any]] = {}
    observed_category_passes: list[bool] = []
    for category in sorted(
        {case["primary_category"] for case in exact_cases.values()}
    ):
        expected_ids = sorted(
            case_id
            for case_id, case in exact_cases.items()
            if case["primary_category"] == category
        )
        category_ids = [case_id for case_id in expected_ids if case_id in paired_ids]
        if category_ids:
            category_groups = sorted(
                {exact_cases[case_id]["source_group"] for case_id in category_ids}
            )
            baseline_group_sad = [
                _sad_mean(
                    [
                        case_id
                        for case_id in category_ids
                        if exact_cases[case_id]["source_group"] == group
                    ],
                    baseline_cases,
                )
                for group in category_groups
            ]
            candidate_group_sad = [
                _sad_mean(
                    [
                        case_id
                        for case_id in category_ids
                        if exact_cases[case_id]["source_group"] == group
                    ],
                    candidate_cases,
                )
                for group in category_groups
            ]
            baseline_sad = math.fsum(baseline_group_sad) / len(category_groups)
            candidate_sad = math.fsum(candidate_group_sad) / len(category_groups)
            denominator = max(baseline_sad, RATIO_DENOMINATOR_FLOOR)
            ratio = candidate_sad / denominator
            observed_passed: bool | None = ratio <= CATEGORY_SAD_RATIO_MAX
            observed_category_passes.append(observed_passed)
        else:
            category_groups = []
            baseline_sad = None
            candidate_sad = None
            ratio = None
            observed_passed = None
        category_complete = promotion_complete and len(category_ids) == len(expected_ids)
        status = (
            "incomplete"
            if not category_complete or observed_passed is None
            else "passed"
            if observed_passed
            else "failed"
        )
        category_rows[category] = {
            "status": status,
            "expected_cases": len(expected_ids),
            "paired_cases": len(category_ids),
            "paired_source_groups": len(category_groups),
            "baseline_sad": baseline_sad,
            "candidate_sad": candidate_sad,
            "candidate_to_baseline_ratio": ratio,
            "maximum_ratio": CATEGORY_SAD_RATIO_MAX,
            "denominator_floor": RATIO_DENOMINATOR_FLOOR,
            "observed_passed": observed_passed,
        }

    categories_observed_pass = (
        all(observed_category_passes)
        if len(observed_category_passes) == len(category_rows) and category_rows
        else None
    )
    categories_status = (
        "incomplete"
        if not promotion_complete or categories_observed_pass is None
        else "passed"
        if categories_observed_pass
        else "failed"
    )
    category_gate = {
        "status": categories_status,
        "maximum_ratio": CATEGORY_SAD_RATIO_MAX,
        "denominator_floor": RATIO_DENOMINATOR_FLOOR,
        "observed_passed": categories_observed_pass,
        "categories": category_rows,
    }

    absolute_rows: dict[str, dict[str, Any]] = {}
    observed_absolute_passes: list[bool] = []
    for case_id in paired_ids:
        metrics = candidate_cases[case_id]["metrics"]
        checks: dict[str, dict[str, Any]] = {}
        opaque_recall_value = metrics["opaque_recall"]
        if opaque_recall_value is not None:
            opaque_passed = opaque_recall_value >= OPAQUE_RECALL_MINIMUM
            checks["opaque_recall"] = {
                "actual": opaque_recall_value,
                "minimum": OPAQUE_RECALL_MINIMUM,
                "passed": opaque_passed,
            }
            observed_absolute_passes.append(opaque_passed)
        empty_false_positive = metrics["empty_scene_false_positive"]
        if empty_false_positive is not None:
            false_positive_passed = (
                empty_false_positive <= EMPTY_FALSE_POSITIVE_MAXIMUM
            )
            prediction_shape = candidate_cases[case_id]["prediction"]["shape"]
            pixel_count = prediction_shape[0] * prediction_shape[1]
            mean_absolute_error = metrics["sad"] * 1000.0 / pixel_count
            mean_error_passed = (
                mean_absolute_error <= EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM
            )
            checks["empty_scene_false_positive"] = {
                "actual": empty_false_positive,
                "maximum": EMPTY_FALSE_POSITIVE_MAXIMUM,
                "passed": false_positive_passed,
            }
            checks["empty_scene_mean_absolute_error"] = {
                "actual": mean_absolute_error,
                "maximum": EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM,
                "passed": mean_error_passed,
            }
            observed_absolute_passes.extend(
                (false_positive_passed, mean_error_passed)
            )
        if checks:
            absolute_rows[case_id] = {
                "source_group": exact_cases[case_id]["source_group"],
                "primary_category": exact_cases[case_id]["primary_category"],
                "passed": all(check["passed"] for check in checks.values()),
                "checks": checks,
            }

    absolute_observed_pass = (
        all(observed_absolute_passes) if observed_absolute_passes else None
    )
    absolute_status = (
        "incomplete"
        if not promotion_complete or absolute_observed_pass is None
        else "passed"
        if absolute_observed_pass
        else "failed"
    )
    absolute_guardrails = {
        "status": absolute_status,
        "observed_passed": absolute_observed_pass,
        "opaque_recall_minimum": OPAQUE_RECALL_MINIMUM,
        "empty_scene_false_positive_maximum": EMPTY_FALSE_POSITIVE_MAXIMUM,
        "empty_scene_mean_absolute_error_maximum": (
            EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM
        ),
        "cases": absolute_rows,
    }

    if not promotion_complete:
        status = "incomplete"
    elif (
        improvement_status == "passed"
        and categories_status == "passed"
        and absolute_status == "passed"
    ):
        status = "passed"
    else:
        status = "failed"
    return {
        "status": status,
        "corpus_release_eligibility": {
            "status": "passed" if corpus_release_eligible else "incomplete",
            "eligible": corpus_release_eligible,
        },
        "automatic_gate_evidence_tiers": sorted(
            AUTOMATIC_GATE_EVIDENCE_TIERS
        ),
        "expected_exact_cases": len(exact_cases),
        "paired_exact_cases": len(paired_ids),
        "excluded_non_gating_cases": len(manifest["cases"]) - len(exact_cases),
        "exact_evidence_coverage": {
            "status": "passed" if exact_evidence_coverage_eligible else "incomplete",
            "required_categories": sorted(required_exact_categories),
            "represented_categories": sorted(represented_exact_categories),
            "missing_categories": missing_exact_categories,
            "minimum_exact_recomposited_source_groups": required_recomposited_groups,
            "exact_recomposited_source_groups": exact_recomposited_groups,
            "exact_recomposited_provenance_identities": sorted(
                exact_recomposited_identities
            ),
            "eligible": exact_evidence_coverage_eligible,
        },
        "removal_strength_eligibility": {
            "status": "passed" if strength_eligible else "incomplete",
            "required": AUTOMATIC_GATE_REMOVAL_STRENGTH,
            "baseline": baseline_strength,
            "candidate": candidate_strength,
            "eligible": strength_eligible,
            "reason": None
            if strength_eligible
            else "automatic promotion requires byte-identical model-baseline strength 50",
        },
        "group_balanced_sad_improvement": improvement_gate,
        "exact_tier_category_regression": category_gate,
        "absolute_alpha_guardrails": absolute_guardrails,
    }


def _review_attestations_by_prediction_set(
    attestations: list[HumanReviewAttestation] | None,
    candidate_prediction_set_ids: set[str],
) -> dict[str, HumanReviewAttestation]:
    by_prediction_set: dict[str, HumanReviewAttestation] = {}
    attestation_ids: set[str] = set()
    for attestation in attestations or []:
        if not isinstance(attestation, HumanReviewAttestation):
            raise QualityReportError(
                "human_review_attestations must contain validated attestations"
            )
        prediction_set_id = attestation.subject["candidate"]["prediction_set_id"]
        if prediction_set_id not in candidate_prediction_set_ids:
            raise QualityReportError(
                f"human-review attestation {attestation.attestation_id} targets "
                f"unknown candidate prediction set {prediction_set_id}"
            )
        if prediction_set_id in by_prediction_set:
            raise QualityReportError(
                f"multiple human-review attestations target {prediction_set_id}"
            )
        if attestation.attestation_id in attestation_ids:
            raise QualityReportError(
                f"duplicate human-review attestation_id: {attestation.attestation_id}"
            )
        by_prediction_set[prediction_set_id] = attestation
        attestation_ids.add(attestation.attestation_id)
    return by_prediction_set


def _promotion_eligibility(
    numeric_status: str,
    human_review: dict[str, Any],
    *,
    producer_revision_bound: bool,
    runtime_source_bound: bool,
    release_runner: bool,
) -> dict[str, Any]:
    human_status = human_review["status"]
    if numeric_status == "failed" or human_status == "failed":
        status = "failed"
    elif (
        numeric_status == "passed"
        and human_status == "passed"
        and producer_revision_bound
        and runtime_source_bound
        and release_runner
    ):
        status = "passed"
    else:
        status = "incomplete"
    reasons: list[str] = []
    if numeric_status != "passed":
        reasons.append(f"automatic numeric gate is {numeric_status}")
    if human_status != "passed":
        reasons.append(
            human_review.get(
                "reason", f"bound human-review gate is {human_status}"
            )
        )
    if not producer_revision_bound:
        reasons.append(
            "producer revision is the all-zero unbound-development identity; "
            "promotion requires a runner with an embedded build revision"
        )
    if not runtime_source_bound:
        reasons.append(
            "ONNX Runtime source/archive/build metadata is unbound; promotion requires "
            "a statically linked runtime with embedded build provenance"
        )
    if not release_runner:
        reasons.append("promotion requires a release-profile qualification runner")
    return {
        "status": status,
        "eligible": status == "passed",
        "numeric_status": numeric_status,
        "human_review_status": human_status,
        "producer_revision_bound": producer_revision_bound,
        "runtime_source_bound": runtime_source_bound,
        "release_runner": release_runner,
        "reasons": reasons,
    }


def evaluate_quality(
    manifest: dict[str, Any],
    corpus_cache_root: Path,
    baseline_index: PredictionIndex,
    candidate_indexes: list[PredictionIndex],
    *,
    corpus_manifest_sha256: str,
    human_review_attestations: list[HumanReviewAttestation] | None = None,
) -> dict[str, Any]:
    """Evaluate numeric evidence and separately compose human promotion evidence."""

    try:
        validate_manifest(manifest)
    except CorpusError as error:
        raise QualityReportError(f"invalid corpus manifest: {error}") from error
    if manifest["metric_protocol"] != PROTOCOL_ID:
        raise QualityReportError(
            f"unsupported metric protocol: {manifest['metric_protocol']!r}"
        )
    if not candidate_indexes:
        raise QualityReportError("at least one candidate prediction index is required")
    corpus_manifest_sha256 = _require_sha256(
        corpus_manifest_sha256, "corpus_manifest_sha256"
    )

    indexes = [baseline_index, *candidate_indexes]
    set_ids: set[str] = set()
    baseline_producer = baseline_index.provenance["producer"]
    producer_revision_bound = any(
        character != "0" for character in baseline_producer["revision"]
    )
    baseline_contracts = baseline_index.provenance["contracts"]
    baseline_runner = baseline_index.provenance["runner"]
    baseline_inference = baseline_index.provenance["inference"]
    runtime_source_bound = (
        baseline_inference["source"]["binding"] == "embedded-build-metadata"
        and baseline_inference["linkage"] == "static"
    )
    release_runner = baseline_runner["build_profile"] == "release"
    if baseline_producer["application"] != QUALIFICATION_APPLICATION:
        raise QualityReportError(
            f"baseline producer must be {QUALIFICATION_APPLICATION}"
        )
    if baseline_contracts != QUALIFICATION_PIPELINE_CONTRACTS:
        raise QualityReportError(
            "baseline must use the exact production qualification pipeline "
            f"{dict(QUALIFICATION_PIPELINE_CONTRACTS)}"
        )
    for prediction_index in indexes:
        if prediction_index.prediction_set_id in set_ids:
            raise QualityReportError(
                "prediction_set_id values must be unique across the report"
            )
        set_ids.add(prediction_index.prediction_set_id)
        if prediction_index.corpus_id != manifest["corpus_id"]:
            raise QualityReportError(
                f"prediction set {prediction_index.prediction_set_id} targets corpus "
                f"{prediction_index.corpus_id}, expected {manifest['corpus_id']}"
            )
        if prediction_index.corpus_manifest_sha256 != corpus_manifest_sha256:
            raise QualityReportError(
                f"prediction set {prediction_index.prediction_set_id} pins corpus "
                f"manifest {prediction_index.corpus_manifest_sha256}, expected "
                f"{corpus_manifest_sha256}"
            )
        if prediction_index.metric_protocol != manifest["metric_protocol"]:
            raise QualityReportError(
                f"prediction set {prediction_index.prediction_set_id} uses metric protocol "
                f"{prediction_index.metric_protocol}, expected {manifest['metric_protocol']}"
            )
        producer = prediction_index.provenance["producer"]
        if producer != baseline_producer:
            raise QualityReportError(
                "all prediction sets must use the same production application, "
                "version, and immutable revision"
            )
        if prediction_index.provenance["runner"] != baseline_runner:
            raise QualityReportError(
                "all prediction sets must use the same content-addressed runner build"
            )
        contracts = prediction_index.provenance["contracts"]
        if contracts != baseline_contracts:
            raise QualityReportError(
                "all prediction sets must use the same production preprocessing and "
                "postprocessing contracts"
            )
        if contracts != QUALIFICATION_PIPELINE_CONTRACTS:
            raise QualityReportError(
                f"prediction set {prediction_index.prediction_set_id} must use the "
                f"exact production qualification pipeline "
                f"{dict(QUALIFICATION_PIPELINE_CONTRACTS)}"
            )
        inference = prediction_index.provenance["inference"]
        if inference != baseline_inference:
            raise QualityReportError(
                "all prediction sets must use the same queried runtime, provider, and "
                "resolved session configuration"
            )

    reviews_by_prediction_set = _review_attestations_by_prediction_set(
        human_review_attestations,
        {index.prediction_set_id for index in candidate_indexes},
    )
    corpus_eligibility = manifest_summary(manifest, mode="release")

    runs = _evaluate_prediction_sets(
        manifest, corpus_cache_root.expanduser().resolve(), indexes
    )
    baseline = runs[0]
    candidate_reports: list[dict[str, Any]] = []
    for candidate in runs[1:]:
        comparison = _comparison(
            manifest,
            baseline,
            candidate,
            corpus_release_eligible=corpus_eligibility["passed"],
        )
        attestation = reviews_by_prediction_set.get(candidate["prediction_set_id"])
        if attestation is None:
            human_review = missing_human_review()
        else:
            try:
                human_review = bind_human_review_attestation(
                    attestation,
                    manifest=manifest,
                    corpus_manifest_sha256=corpus_manifest_sha256,
                    candidate=candidate,
                )
            except HumanReviewError as error:
                raise QualityReportError(
                    f"invalid human-review attestation: {error}"
                ) from error
        promotion_eligibility = _promotion_eligibility(
            comparison["status"],
            human_review,
            producer_revision_bound=producer_revision_bound,
            runtime_source_bound=runtime_source_bound,
            release_runner=release_runner,
        )
        candidate_reports.append(
            {
                **candidate,
                "status": comparison["status"],
                "status_scope": "numeric-only",
                "numeric_status": comparison["status"],
                "comparison": comparison,
                "human_review": human_review,
                "promotion_eligibility": promotion_eligibility,
            }
        )

    comparison_statuses = [
        candidate["comparison"]["status"] for candidate in candidate_reports
    ]
    if "incomplete" in comparison_statuses:
        status = "incomplete"
    elif "failed" in comparison_statuses:
        status = "failed"
    else:
        status = "passed"
    promotion_statuses = [
        candidate["promotion_eligibility"]["status"]
        for candidate in candidate_reports
    ]
    if "incomplete" in promotion_statuses:
        promotion_status = "incomplete"
    elif "failed" in promotion_statuses:
        promotion_status = "failed"
    else:
        promotion_status = "passed"
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "corpus_id": manifest["corpus_id"],
        "corpus_manifest_sha256": corpus_manifest_sha256,
        "metric_protocol": manifest["metric_protocol"],
        "metric_contract": dict(manifest["metric_contract"]),
        "status": status,
        "status_scope": "numeric-only",
        "numeric_status": status,
        "promotion_eligibility": {
            "status": promotion_status,
            "eligible": promotion_status == "passed",
            "required_evidence": [
                "automatic-numeric",
                "bound-human-review",
                "embedded-source-revision",
                "content-addressed-runner",
                "bound-static-runtime-build",
                "release-profile-runner",
            ],
            "candidates": [
                {
                    "prediction_set_id": candidate["prediction_set_id"],
                    "status": candidate["promotion_eligibility"]["status"],
                    "eligible": candidate["promotion_eligibility"]["eligible"],
                }
                for candidate in candidate_reports
            ],
        },
        "corpus_release_eligibility": corpus_eligibility,
        "execution_profile": {
            "producer": baseline_producer,
            "producer_revision_bound": producer_revision_bound,
            "runner": baseline_runner,
            "runtime_source_bound": runtime_source_bound,
            "release_runner": release_runner,
            "contracts": dict(QUALIFICATION_PIPELINE_CONTRACTS),
            "inference": baseline_inference,
        },
        "policy": {
            "automatic_gate_evidence_tiers": sorted(
                AUTOMATIC_GATE_EVIDENCE_TIERS
            ),
            "all_other_evidence": "reported-only",
            "aggregation": dict(EXPECTED_AGGREGATION),
            "candidate_group_balanced_sad_ratio_max": GROUP_BALANCED_SAD_RATIO_MAX,
            "exact_tier_category_sad_ratio_max": CATEGORY_SAD_RATIO_MAX,
            "ratio_denominator_floor": RATIO_DENOMINATOR_FLOOR,
            "required_removal_strength": AUTOMATIC_GATE_REMOVAL_STRENGTH,
            "opaque_recall_minimum": OPAQUE_RECALL_MINIMUM,
            "empty_scene_false_positive_maximum": EMPTY_FALSE_POSITIVE_MAXIMUM,
            "empty_scene_mean_absolute_error_maximum": (
                EMPTY_MEAN_ABSOLUTE_ERROR_MAXIMUM
            ),
            "required_exact_categories": manifest["quality_gate_requirements"][
                "required_exact_categories"
            ],
            "minimum_exact_recomposited_source_groups": manifest[
                "quality_gate_requirements"
            ]["minimum_exact_recomposited_source_groups"],
        },
        "baseline": baseline,
        "candidates": candidate_reports,
    }


def evaluate_quality_paths(
    manifest_path: Path,
    corpus_cache_root: Path,
    baseline_index_path: Path,
    candidate_index_paths: list[Path],
    human_review_paths: list[Path] | None = None,
) -> dict[str, Any]:
    """Path-oriented wrapper used by the command-line entry point."""

    manifest, manifest_sha256 = load_corpus_manifest(manifest_path)
    baseline = load_prediction_index(baseline_index_path)
    candidates = [load_prediction_index(path) for path in candidate_index_paths]
    try:
        attestations = [
            load_human_review_attestation(path)
            for path in human_review_paths or []
        ]
    except HumanReviewError as error:
        raise QualityReportError(
            f"invalid human-review attestation: {error}"
        ) from error
    return evaluate_quality(
        manifest,
        corpus_cache_root,
        baseline,
        candidates,
        corpus_manifest_sha256=manifest_sha256,
        human_review_attestations=attestations,
    )
