from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from export_tools.human_review import (
    HUMAN_REVIEW_PROTOCOL,
    REQUIRED_HUMAN_REVIEW_SLICES,
    HumanReviewError,
    bind_human_review_attestation,
    load_human_review_attestation,
    missing_human_review,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
HUMAN_REVIEW_SCHEMA = (
    REPOSITORY_ROOT
    / "quality"
    / "golden"
    / "v1"
    / "human-review-attestation.schema.json"
)


def _manifest() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    for review_slice, identifiers in {
        "portrait-hair": ["hair-a", "hair-b"],
        "fur": ["fur-a"],
        "thin-structures": ["thin-a", "thin-b"],
        "empty": ["empty-a"],
    }.items():
        cases.extend(
            {
                "id": identifier,
                "primary_category": review_slice,
                "human_review_slices": [review_slice],
            }
            for identifier in identifiers
        )
    # A secondary slice must be reviewed even when it is not the primary category.
    cases.append(
        {
            "id": "soft-hair",
            "primary_category": "translucent",
            "human_review_slices": ["portrait-hair", "soft-alpha"],
        }
    )
    return {
        "corpus_id": "fixture-corpus",
        "metric_protocol": "bgd-alpha-metrics-v1",
        "cases": cases,
    }


def _candidate() -> dict[str, Any]:
    return {
        "prediction_set_id": "candidate-run",
        "model_id": "candidate-model",
        "prediction_index": {"sha256": "1" * 64, "size_bytes": 4096},
        "provenance": {
            "producer": {
                "application": "bg-destroyer-9000",
                "version": "0.1.0",
                "revision": "2" * 40,
            },
            "model": {
                "artifact_sha256": "3" * 64,
                "manifest_sha256": "4" * 64,
            },
        },
        "cases": [
            {"case_id": case["id"], "status": "evaluated"}
            for case in _manifest()["cases"]
        ],
    }


def _document() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "attestation_id": "candidate-run-review-20260809",
        "subject": {
            "candidate": {
                "prediction_set_id": "candidate-run",
                "model_id": "candidate-model",
                "prediction_index_sha256": "1" * 64,
                "prediction_index_size_bytes": 4096,
                "model_artifact_sha256": "3" * 64,
                "model_manifest_sha256": "4" * 64,
            },
            "corpus": {
                "corpus_id": "fixture-corpus",
                "manifest_sha256": "5" * 64,
                "metric_protocol": "bgd-alpha-metrics-v1",
            },
            "producer": {
                "application": "bg-destroyer-9000",
                "version": "0.1.0",
                "revision": "2" * 40,
            },
        },
        "review": {
            "protocol": HUMAN_REVIEW_PROTOCOL,
            "reviewer_name": "Ada Lovelace",
            "reviewer_affiliation": "Independent release reviewer",
            "review_date": "2026-08-08",
            "dispositions": [
                {
                    "slice": "portrait-hair",
                    "reviewed_case_ids": ["hair-a", "hair-b", "soft-hair"],
                    "disposition": "passed",
                    "notes": "Fine hair remains attached without visible background halos.",
                },
                {
                    "slice": "fur",
                    "reviewed_case_ids": ["fur-a"],
                    "disposition": "passed",
                    "notes": "Fur boundary detail remains continuous across the reviewed frame.",
                },
                {
                    "slice": "thin-structures",
                    "reviewed_case_ids": ["thin-a", "thin-b"],
                    "disposition": "passed",
                    "notes": "All isolated thin structures remain present at inspection zoom.",
                },
                {
                    "slice": "empty",
                    "reviewed_case_ids": ["empty-a"],
                    "disposition": "passed",
                    "notes": "Empty scenes contain no visible foreground hallucinations.",
                },
            ],
        },
    }


def _write(root: Path, document: dict[str, Any]) -> Path:
    path = root / "review.json"
    path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


class HumanReviewAttestationTests(unittest.TestCase):
    def test_schema_declares_the_same_closed_protocol(self) -> None:
        schema = json.loads(HUMAN_REVIEW_SCHEMA.read_text(encoding="utf-8"))
        review = schema["properties"]["review"]["properties"]
        self.assertEqual(review["protocol"]["const"], HUMAN_REVIEW_PROTOCOL)
        slices = review["dispositions"]["items"]["properties"]["slice"]["enum"]
        self.assertEqual(tuple(slices), REQUIRED_HUMAN_REVIEW_SLICES)
        self.assertFalse(schema["additionalProperties"])

    def test_valid_attestation_is_content_addressed_and_bound(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = _write(Path(temporary), _document())
            attestation = load_human_review_attestation(path)
            result = bind_human_review_attestation(
                attestation,
                manifest=_manifest(),
                corpus_manifest_sha256="5" * 64,
                candidate=_candidate(),
            )
            data = path.read_bytes()

        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["eligible"])
        self.assertEqual(
            result["attestation"]["sha256"], hashlib.sha256(data).hexdigest()
        )
        self.assertEqual(result["attestation"]["size_bytes"], len(data))
        self.assertEqual(
            [row["slice"] for row in result["dispositions"]],
            list(REQUIRED_HUMAN_REVIEW_SLICES),
        )

    def test_a_valid_failed_disposition_is_a_conclusive_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            document = _document()
            document["review"]["dispositions"][1]["disposition"] = "failed"
            path = _write(Path(temporary), document)
            result = bind_human_review_attestation(
                load_human_review_attestation(path),
                manifest=_manifest(),
                corpus_manifest_sha256="5" * 64,
                candidate=_candidate(),
            )

        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["eligible"])

    def test_every_candidate_and_run_identity_field_is_fail_closed(self) -> None:
        mutations = {
            "prediction set": lambda document: document["subject"]["candidate"].__setitem__(
                "prediction_set_id", "another-run"
            ),
            "model id": lambda document: document["subject"]["candidate"].__setitem__(
                "model_id", "another-model"
            ),
            "prediction index hash": lambda document: document["subject"][
                "candidate"
            ].__setitem__("prediction_index_sha256", "9" * 64),
            "prediction index size": lambda document: document["subject"][
                "candidate"
            ].__setitem__("prediction_index_size_bytes", 4097),
            "model hash": lambda document: document["subject"]["candidate"].__setitem__(
                "model_artifact_sha256", "9" * 64
            ),
            "model manifest": lambda document: document["subject"][
                "candidate"
            ].__setitem__("model_manifest_sha256", "9" * 64),
            "corpus id": lambda document: document["subject"]["corpus"].__setitem__(
                "corpus_id", "another-corpus"
            ),
            "corpus manifest": lambda document: document["subject"][
                "corpus"
            ].__setitem__("manifest_sha256", "9" * 64),
            "metric protocol": lambda document: document["subject"][
                "corpus"
            ].__setitem__("metric_protocol", "another-protocol"),
            "producer application": lambda document: document["subject"][
                "producer"
            ].__setitem__("application", "another-app"),
            "producer version": lambda document: document["subject"][
                "producer"
            ].__setitem__("version", "0.2.0"),
            "producer revision": lambda document: document["subject"][
                "producer"
            ].__setitem__("revision", "9" * 40),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                document = _document()
                mutate(document)
                attestation = load_human_review_attestation(
                    _write(Path(temporary), document)
                )
                with self.assertRaisesRegex(HumanReviewError, "binds"):
                    bind_human_review_attestation(
                        attestation,
                        manifest=_manifest(),
                        corpus_manifest_sha256="5" * 64,
                        candidate=_candidate(),
                    )

    def test_slice_coverage_must_exactly_match_the_bound_corpus(self) -> None:
        mutations = {
            "missing case": lambda row: row["reviewed_case_ids"].remove("hair-b"),
            "unexpected case": lambda row: row["reviewed_case_ids"].append(
                "unreviewed-case"
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                document = _document()
                mutate(document["review"]["dispositions"][0])
                document["review"]["dispositions"][0]["reviewed_case_ids"].sort()
                attestation = load_human_review_attestation(
                    _write(Path(temporary), document)
                )
                with self.assertRaisesRegex(HumanReviewError, "exact portrait-hair"):
                    bind_human_review_attestation(
                        attestation,
                        manifest=_manifest(),
                        corpus_manifest_sha256="5" * 64,
                        candidate=_candidate(),
                    )

    def test_attestation_cannot_claim_an_unavailable_candidate_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            attestation = load_human_review_attestation(
                _write(Path(temporary), _document())
            )
            candidate = _candidate()
            next(
                row for row in candidate["cases"] if row["case_id"] == "hair-a"
            )["status"] = "error"
            with self.assertRaisesRegex(HumanReviewError, "unavailable candidate"):
                bind_human_review_attestation(
                    attestation,
                    manifest=_manifest(),
                    corpus_manifest_sha256="5" * 64,
                    candidate=candidate,
                )

    def test_placeholders_invalid_dates_and_unknown_dispositions_are_rejected(self) -> None:
        mutations = {
            "placeholder reviewer": lambda document: document["review"].__setitem__(
                "reviewer_name", "Unknown"
            ),
            "automated affiliation": lambda document: document["review"].__setitem__(
                "reviewer_affiliation", "Automated"
            ),
            "placeholder notes": lambda document: document["review"][
                "dispositions"
            ][0].__setitem__("notes", "<replace with review notes>"),
            "invalid date": lambda document: document["review"].__setitem__(
                "review_date", "2026-02-30"
            ),
            "future date": lambda document: document["review"].__setitem__(
                "review_date", (date.today() + timedelta(days=1)).isoformat()
            ),
            "unknown disposition": lambda document: document["review"][
                "dispositions"
            ][0].__setitem__("disposition", "pending"),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                document = _document()
                mutate(document)
                with self.assertRaises(HumanReviewError):
                    load_human_review_attestation(_write(Path(temporary), document))

    def test_missing_duplicate_and_unsorted_slice_evidence_is_rejected(self) -> None:
        mutations = {
            "missing slice": lambda document: document["review"][
                "dispositions"
            ].pop(),
            "duplicate slice": lambda document: document["review"][
                "dispositions"
            ][3].__setitem__("slice", "fur"),
            "unsorted ids": lambda document: document["review"][
                "dispositions"
            ][0].__setitem__("reviewed_case_ids", ["soft-hair", "hair-b", "hair-a"]),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                document = _document()
                mutate(document)
                with self.assertRaises(HumanReviewError):
                    load_human_review_attestation(_write(Path(temporary), document))

    def test_duplicate_json_keys_and_symlinked_attestations_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = _write(root, _document())
            duplicate = root / "duplicate.json"
            duplicate.write_text(
                path.read_text(encoding="utf-8").replace(
                    '"schema_version": 1,',
                    '"schema_version": 1, "schema_version": 1,',
                    1,
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(HumanReviewError, "duplicate JSON"):
                load_human_review_attestation(duplicate)
            symlink = root / "review-link.json"
            symlink.symlink_to(path)
            with self.assertRaisesRegex(HumanReviewError, "regular file"):
                load_human_review_attestation(symlink)

    def test_missing_review_is_explicitly_non_promotable(self) -> None:
        result = missing_human_review()
        self.assertEqual(result["status"], "incomplete")
        self.assertFalse(result["eligible"])
        self.assertEqual(
            result["required_slices"], list(REQUIRED_HUMAN_REVIEW_SLICES)
        )


if __name__ == "__main__":
    unittest.main()
