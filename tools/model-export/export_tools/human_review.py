"""Strict human-review attestations for candidate quality promotion.

The numerical quality report and the human edge review are deliberately separate
evidence.  An attestation is useful only after it is bound to the exact candidate
prediction index, model artifact and manifest, corpus root manifest, and production
revision that the reviewer inspected.  This module performs no network access and
does not attempt to infer human approval from metric values.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping


HUMAN_REVIEW_SCHEMA_VERSION = 1
HUMAN_REVIEW_PROTOCOL = "bgd-human-alpha-review-v1"
REQUIRED_HUMAN_REVIEW_SLICES = (
    "portrait-hair",
    "fur",
    "thin-structures",
    "empty",
)
HUMAN_REVIEW_DISPOSITIONS = frozenset({"passed", "failed"})
MAX_HUMAN_REVIEW_BYTES = 1024 * 1024

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_VERSION_PATTERN = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+"
    r"(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?"
    r"(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$"
)
_REVISION_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_TOP_LEVEL_KEYS = frozenset(
    {"schema_version", "attestation_id", "subject", "review"}
)
_SUBJECT_KEYS = frozenset({"candidate", "corpus", "producer"})
_CANDIDATE_KEYS = frozenset(
    {
        "prediction_set_id",
        "model_id",
        "prediction_index_sha256",
        "prediction_index_size_bytes",
        "model_artifact_sha256",
        "model_manifest_sha256",
    }
)
_CORPUS_KEYS = frozenset({"corpus_id", "manifest_sha256", "metric_protocol"})
_PRODUCER_KEYS = frozenset({"application", "version", "revision"})
_REVIEW_KEYS = frozenset(
    {
        "protocol",
        "reviewer_name",
        "reviewer_affiliation",
        "review_date",
        "dispositions",
    }
)
_DISPOSITION_KEYS = frozenset(
    {"slice", "reviewed_case_ids", "disposition", "notes"}
)
_PLACEHOLDER_TEXT = frozenset(
    {
        "anonymous",
        "automated",
        "automation",
        "example",
        "n a",
        "na",
        "none",
        "pending",
        "placeholder",
        "reviewer",
        "sample",
        "tbd",
        "test",
        "test reviewer",
        "todo",
        "unknown",
    }
)
_PLACEHOLDER_MARKERS = (
    "<replace",
    "replace me",
    "placeholder",
    "to be determined",
)


class HumanReviewError(RuntimeError):
    """Raised when an attestation is malformed or bound to different evidence."""


@dataclass(frozen=True)
class HumanReviewAttestation:
    """A normalized attestation plus its exact on-disk identity."""

    attestation_id: str
    subject: dict[str, Any]
    review: dict[str, Any]
    sha256: str
    size_bytes: int


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise HumanReviewError(f"duplicate JSON object key: {key!r}")
        value[key] = item
    return value


def _require_exact_keys(
    value: Mapping[str, Any], keys: frozenset[str], label: str
) -> None:
    actual = set(value)
    missing = sorted(keys - actual)
    unexpected = sorted(actual - keys)
    if missing or unexpected:
        details: list[str] = []
        if missing:
            details.append(f"missing {missing}")
        if unexpected:
            details.append(f"unexpected {unexpected}")
        raise HumanReviewError(f"{label} has invalid fields: {', '.join(details)}")


def _require_object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise HumanReviewError(f"{label} must be an object")
    return value


def _require_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise HumanReviewError(
            f"{label} must be lowercase ASCII beginning with a letter or digit"
        )
    return value


def _require_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_PATTERN.fullmatch(value):
        raise HumanReviewError(f"{label} must be a lowercase 64-character SHA-256")
    return value


def _require_positive_integer(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise HumanReviewError(f"{label} must be a positive integer")
    return value


def _require_nonplaceholder_text(
    value: Any,
    label: str,
    *,
    minimum_length: int,
    single_line: bool,
) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise HumanReviewError(f"{label} must be a trimmed string")
    if len(value) < minimum_length or not any(character.isalpha() for character in value):
        raise HumanReviewError(f"{label} is too short to identify real review evidence")
    if any(ord(character) < 32 for character in value if character not in "\n\t"):
        raise HumanReviewError(f"{label} contains a control character")
    if single_line and any(character in value for character in "\r\n\t"):
        raise HumanReviewError(f"{label} must be a single line")
    normalized = " ".join(re.findall(r"[\w]+", value.casefold()))
    if normalized in _PLACEHOLDER_TEXT or any(
        marker in value.casefold() for marker in _PLACEHOLDER_MARKERS
    ):
        raise HumanReviewError(f"{label} must not be placeholder or automated evidence")
    return value


def _validate_candidate(value: Any) -> dict[str, Any]:
    candidate = _require_object(value, "subject.candidate")
    _require_exact_keys(candidate, _CANDIDATE_KEYS, "subject.candidate")
    return {
        "prediction_set_id": _require_id(
            candidate["prediction_set_id"], "subject.candidate.prediction_set_id"
        ),
        "model_id": _require_id(candidate["model_id"], "subject.candidate.model_id"),
        "prediction_index_sha256": _require_sha256(
            candidate["prediction_index_sha256"],
            "subject.candidate.prediction_index_sha256",
        ),
        "prediction_index_size_bytes": _require_positive_integer(
            candidate["prediction_index_size_bytes"],
            "subject.candidate.prediction_index_size_bytes",
        ),
        "model_artifact_sha256": _require_sha256(
            candidate["model_artifact_sha256"],
            "subject.candidate.model_artifact_sha256",
        ),
        "model_manifest_sha256": _require_sha256(
            candidate["model_manifest_sha256"],
            "subject.candidate.model_manifest_sha256",
        ),
    }


def _validate_corpus(value: Any) -> dict[str, str]:
    corpus = _require_object(value, "subject.corpus")
    _require_exact_keys(corpus, _CORPUS_KEYS, "subject.corpus")
    return {
        "corpus_id": _require_id(corpus["corpus_id"], "subject.corpus.corpus_id"),
        "manifest_sha256": _require_sha256(
            corpus["manifest_sha256"], "subject.corpus.manifest_sha256"
        ),
        "metric_protocol": _require_id(
            corpus["metric_protocol"], "subject.corpus.metric_protocol"
        ),
    }


def _validate_producer(value: Any) -> dict[str, str]:
    producer = _require_object(value, "subject.producer")
    _require_exact_keys(producer, _PRODUCER_KEYS, "subject.producer")
    application = _require_id(
        producer["application"], "subject.producer.application"
    )
    version = producer["version"]
    if not isinstance(version, str) or not _VERSION_PATTERN.fullmatch(version):
        raise HumanReviewError("subject.producer.version must be a SemVer version")
    revision = producer["revision"]
    if not isinstance(revision, str) or not _REVISION_PATTERN.fullmatch(revision):
        raise HumanReviewError(
            "subject.producer.revision must be a lowercase 40- or 64-character "
            "immutable revision hash"
        )
    return {"application": application, "version": version, "revision": revision}


def _validate_dispositions(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise HumanReviewError("review.dispositions must be an array")
    if len(value) != len(REQUIRED_HUMAN_REVIEW_SLICES):
        raise HumanReviewError(
            "review.dispositions must contain exactly one row for every required slice"
        )
    rows: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(value):
        label = f"review.dispositions[{index}]"
        row = _require_object(raw, label)
        _require_exact_keys(row, _DISPOSITION_KEYS, label)
        review_slice = row["slice"]
        if review_slice not in REQUIRED_HUMAN_REVIEW_SLICES:
            raise HumanReviewError(
                f"{label}.slice must be one of {list(REQUIRED_HUMAN_REVIEW_SLICES)}"
            )
        if review_slice in rows:
            raise HumanReviewError(f"duplicate human-review slice: {review_slice}")
        case_ids = row["reviewed_case_ids"]
        if not isinstance(case_ids, list) or not case_ids:
            raise HumanReviewError(f"{label}.reviewed_case_ids must be a non-empty array")
        normalized_ids: list[str] = []
        seen_ids: set[str] = set()
        for case_index, case_id in enumerate(case_ids):
            normalized_id = _require_id(
                case_id, f"{label}.reviewed_case_ids[{case_index}]"
            )
            if normalized_id in seen_ids:
                raise HumanReviewError(
                    f"{label}.reviewed_case_ids must not contain duplicates"
                )
            seen_ids.add(normalized_id)
            normalized_ids.append(normalized_id)
        if normalized_ids != sorted(normalized_ids):
            raise HumanReviewError(
                f"{label}.reviewed_case_ids must be sorted for deterministic review"
            )
        disposition = row["disposition"]
        if disposition not in HUMAN_REVIEW_DISPOSITIONS:
            raise HumanReviewError(
                f"{label}.disposition must be passed or failed; unknown/pending is invalid"
            )
        notes = _require_nonplaceholder_text(
            row["notes"], f"{label}.notes", minimum_length=20, single_line=False
        )
        rows[review_slice] = {
            "slice": review_slice,
            "reviewed_case_ids": normalized_ids,
            "disposition": disposition,
            "notes": notes,
        }
    missing = sorted(set(REQUIRED_HUMAN_REVIEW_SLICES) - set(rows))
    if missing:
        raise HumanReviewError(f"review.dispositions is missing required slices: {missing}")
    return [rows[review_slice] for review_slice in REQUIRED_HUMAN_REVIEW_SLICES]


def _validate_document(value: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    _require_exact_keys(value, _TOP_LEVEL_KEYS, "human-review attestation")
    schema_version = value["schema_version"]
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != HUMAN_REVIEW_SCHEMA_VERSION
    ):
        raise HumanReviewError("human-review schema_version must be 1")
    attestation_id = _require_id(value["attestation_id"], "attestation_id")

    raw_subject = _require_object(value["subject"], "subject")
    _require_exact_keys(raw_subject, _SUBJECT_KEYS, "subject")
    subject = {
        "candidate": _validate_candidate(raw_subject["candidate"]),
        "corpus": _validate_corpus(raw_subject["corpus"]),
        "producer": _validate_producer(raw_subject["producer"]),
    }

    raw_review = _require_object(value["review"], "review")
    _require_exact_keys(raw_review, _REVIEW_KEYS, "review")
    if raw_review["protocol"] != HUMAN_REVIEW_PROTOCOL:
        raise HumanReviewError(
            f"review.protocol must be exactly {HUMAN_REVIEW_PROTOCOL}"
        )
    reviewer_name = _require_nonplaceholder_text(
        raw_review["reviewer_name"],
        "review.reviewer_name",
        minimum_length=3,
        single_line=True,
    )
    reviewer_affiliation = _require_nonplaceholder_text(
        raw_review["reviewer_affiliation"],
        "review.reviewer_affiliation",
        minimum_length=3,
        single_line=True,
    )
    review_date = raw_review["review_date"]
    if not isinstance(review_date, str):
        raise HumanReviewError("review.review_date must be a real ISO date")
    try:
        parsed_date = date.fromisoformat(review_date)
    except ValueError as error:
        raise HumanReviewError("review.review_date must be a real ISO date") from error
    if parsed_date.isoformat() != review_date:
        raise HumanReviewError("review.review_date must use canonical YYYY-MM-DD form")
    if parsed_date > date.today():
        raise HumanReviewError("review.review_date must not be in the future")
    review = {
        "protocol": HUMAN_REVIEW_PROTOCOL,
        "reviewer_name": reviewer_name,
        "reviewer_affiliation": reviewer_affiliation,
        "review_date": review_date,
        "dispositions": _validate_dispositions(raw_review["dispositions"]),
    }
    return attestation_id, subject, review


def load_human_review_attestation(path: Path) -> HumanReviewAttestation:
    """Load an exact-key, non-symlinked local attestation and hash its bytes."""
    expanded = path.expanduser()
    try:
        metadata = expanded.lstat()
    except OSError as error:
        raise HumanReviewError(f"cannot stat human-review attestation {path}: {error}") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise HumanReviewError("human-review attestation must be a regular file")
    if metadata.st_size <= 0 or metadata.st_size > MAX_HUMAN_REVIEW_BYTES:
        raise HumanReviewError(
            "human-review attestation has an invalid byte size or exceeds 1 MiB"
        )
    try:
        data = expanded.read_bytes()
    except OSError as error:
        raise HumanReviewError(f"cannot read human-review attestation {path}: {error}") from error
    if len(data) != metadata.st_size:
        raise HumanReviewError("human-review attestation changed while it was read")
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except HumanReviewError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HumanReviewError(
            f"cannot parse human-review attestation {path}: {error}"
        ) from error
    if not isinstance(value, dict):
        raise HumanReviewError("human-review attestation must be a JSON object")
    attestation_id, subject, review = _validate_document(value)
    return HumanReviewAttestation(
        attestation_id=attestation_id,
        subject=subject,
        review=review,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


def _expected_subject(
    manifest: Mapping[str, Any],
    corpus_manifest_sha256: str,
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    try:
        provenance = candidate["provenance"]
        model = provenance["model"]
        producer = provenance["producer"]
        prediction_index = candidate["prediction_index"]
        return {
            "candidate": {
                "prediction_set_id": candidate["prediction_set_id"],
                "model_id": candidate["model_id"],
                "prediction_index_sha256": prediction_index["sha256"],
                "prediction_index_size_bytes": prediction_index["size_bytes"],
                "model_artifact_sha256": model["artifact_sha256"],
                "model_manifest_sha256": model["manifest_sha256"],
            },
            "corpus": {
                "corpus_id": manifest["corpus_id"],
                "manifest_sha256": corpus_manifest_sha256,
                "metric_protocol": manifest["metric_protocol"],
            },
            "producer": {
                "application": producer["application"],
                "version": producer["version"],
                "revision": producer["revision"],
            },
        }
    except (KeyError, TypeError) as error:
        raise HumanReviewError(
            f"candidate report is missing required evidence identity: {error}"
        ) from error


def _slice_case_ids(
    manifest: Mapping[str, Any], review_slice: str
) -> list[str]:
    try:
        cases = manifest["cases"]
        return sorted(
            case["id"]
            for case in cases
            if case["primary_category"] == review_slice
            or review_slice in case["human_review_slices"]
        )
    except (KeyError, TypeError) as error:
        raise HumanReviewError(
            f"corpus manifest cannot provide human-review slices: {error}"
        ) from error


def _candidate_case_statuses(candidate: Mapping[str, Any]) -> dict[str, str]:
    try:
        rows = candidate["cases"]
        statuses = {row["case_id"]: row["status"] for row in rows}
    except (KeyError, TypeError) as error:
        raise HumanReviewError(
            f"candidate report cannot prove reviewed case outputs: {error}"
        ) from error
    if len(statuses) != len(rows):
        raise HumanReviewError("candidate report contains duplicate case results")
    return statuses


def bind_human_review_attestation(
    attestation: HumanReviewAttestation,
    *,
    manifest: Mapping[str, Any],
    corpus_manifest_sha256: str,
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind an attestation to one evaluated candidate and return its gate result."""

    expected_subject = _expected_subject(manifest, corpus_manifest_sha256, candidate)
    candidate_case_statuses = _candidate_case_statuses(candidate)
    for group, expected_values in expected_subject.items():
        actual_values = attestation.subject[group]
        for field, expected in expected_values.items():
            actual = actual_values[field]
            if actual != expected:
                raise HumanReviewError(
                    f"attestation {attestation.attestation_id} binds {group}.{field} "
                    f"to {actual!r}, expected {expected!r}"
                )

    dispositions: list[dict[str, Any]] = []
    for row in attestation.review["dispositions"]:
        expected_case_ids = _slice_case_ids(manifest, row["slice"])
        if not expected_case_ids:
            raise HumanReviewError(
                f"corpus has no cases for required human-review slice {row['slice']}"
            )
        if row["reviewed_case_ids"] != expected_case_ids:
            missing = sorted(set(expected_case_ids) - set(row["reviewed_case_ids"]))
            unexpected = sorted(set(row["reviewed_case_ids"]) - set(expected_case_ids))
            raise HumanReviewError(
                f"attestation {attestation.attestation_id} does not cover the exact "
                f"{row['slice']} slice; missing={missing}, unexpected={unexpected}"
            )
        unavailable = [
            case_id
            for case_id in expected_case_ids
            if candidate_case_statuses.get(case_id) != "evaluated"
        ]
        if unavailable:
            raise HumanReviewError(
                f"attestation {attestation.attestation_id} claims review of unavailable "
                f"candidate outputs in {row['slice']}: {unavailable}"
            )
        dispositions.append(
            {
                "slice": row["slice"],
                "reviewed_case_ids": row["reviewed_case_ids"],
                "disposition": row["disposition"],
                "notes": row["notes"],
            }
        )

    passed = all(row["disposition"] == "passed" for row in dispositions)
    return {
        "status": "passed" if passed else "failed",
        "eligible": passed,
        "required_slices": list(REQUIRED_HUMAN_REVIEW_SLICES),
        "attestation": {
            "attestation_id": attestation.attestation_id,
            "sha256": attestation.sha256,
            "size_bytes": attestation.size_bytes,
            "protocol": attestation.review["protocol"],
            "reviewer_name": attestation.review["reviewer_name"],
            "reviewer_affiliation": attestation.review["reviewer_affiliation"],
            "review_date": attestation.review["review_date"],
        },
        "dispositions": dispositions,
    }


def missing_human_review() -> dict[str, Any]:
    """Return the explicit non-promotable state used when no attestation is supplied."""

    return {
        "status": "incomplete",
        "eligible": False,
        "required_slices": list(REQUIRED_HUMAN_REVIEW_SLICES),
        "attestation": None,
        "dispositions": [],
        "reason": "a bound human-review attestation is required for promotion",
    }
