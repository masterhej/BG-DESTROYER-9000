from __future__ import annotations

import copy
import hashlib
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from export_tools.exact_alpha_attestation import (
    DEFAULT_REGISTRY_PATH,
    REGISTRY_ID,
)
from export_tools.golden_metrics import PROTOCOL_ID
from export_tools.human_review import (
    HUMAN_REVIEW_PROTOCOL,
    load_human_review_attestation,
)
from export_tools.metric_contract import (
    METRIC_CONTRACT_ID,
    METRIC_CONTRACT_PATH,
    METRIC_CONTRACT_SHA256,
    METRIC_CONTRACT_SIZE_BYTES,
)
from export_tools.quality_report import (
    AUTOMATIC_GATE_EVIDENCE_TIERS,
    QualityReportError,
    evaluate_quality,
    load_corpus_manifest,
    load_prediction_index,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
GOLDEN_MANIFEST = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.json"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _alpha_png(alpha: np.ndarray) -> bytes:
    output = io.BytesIO()
    Image.fromarray(np.asarray(alpha, dtype=np.uint8), mode="L").save(
        output, format="PNG"
    )
    return output.getvalue()


def _case(
    identifier: str,
    source_group: str,
    category: str,
    evidence_tier: str,
) -> dict[str, str]:
    return {
        "id": identifier,
        "source_group": source_group,
        "category": category,
        "evidence_tier": evidence_tier,
    }


def _human_review_document(
    fixture: "QualityFixture", candidate: Any
) -> dict[str, Any]:
    dispositions: list[dict[str, Any]] = []
    for review_slice in ("portrait-hair", "fur", "thin-structures", "empty"):
        case_ids = sorted(
            case["id"]
            for case in fixture.manifest["cases"]
            if case["primary_category"] == review_slice
            or review_slice in case["human_review_slices"]
        )
        dispositions.append(
            {
                "slice": review_slice,
                "reviewed_case_ids": case_ids,
                "disposition": "passed",
                "notes": f"Human inspection passed every {review_slice} fixture case.",
            }
        )
    return {
        "schema_version": 1,
        "attestation_id": "candidate-human-review-20260809",
        "subject": {
            "candidate": {
                "prediction_set_id": candidate.prediction_set_id,
                "model_id": candidate.model_id,
                "prediction_index_sha256": candidate.index_sha256,
                "prediction_index_size_bytes": candidate.index_size_bytes,
                "model_artifact_sha256": candidate.provenance["model"][
                    "artifact_sha256"
                ],
                "model_manifest_sha256": candidate.provenance["model"][
                    "manifest_sha256"
                ],
            },
            "corpus": {
                "corpus_id": fixture.manifest["corpus_id"],
                "manifest_sha256": fixture.corpus_manifest_sha256,
                "metric_protocol": fixture.manifest["metric_protocol"],
            },
            "producer": dict(candidate.provenance["producer"]),
        },
        "review": {
            "protocol": HUMAN_REVIEW_PROTOCOL,
            "reviewer_name": "Grace Hopper",
            "reviewer_affiliation": "Independent release reviewer",
            "review_date": "2026-08-08",
            "dispositions": dispositions,
        },
    }


class QualityFixture:
    def __init__(self, root: Path, cases: list[dict[str, str]]) -> None:
        self.root = root
        self.cache = root / "corpus-cache"
        self.cache.mkdir()
        self.cases = cases
        self.corpus_manifest_sha256 = "7" * 64
        categories = sorted({case["category"] for case in cases})
        self.manifest: dict[str, Any] = {
            "schema_version": 1,
            "corpus_id": "quality-report-fixture",
            "status": "release-candidate",
            "metric_protocol": PROTOCOL_ID,
            "metric_contract": {
                "id": METRIC_CONTRACT_ID,
                "protocol_id": PROTOCOL_ID,
                "path": METRIC_CONTRACT_PATH,
                "sha256": METRIC_CONTRACT_SHA256,
                "size_bytes": METRIC_CONTRACT_SIZE_BYTES,
            },
            "exact_alpha_attestation_registry": {
                "id": REGISTRY_ID,
                "path": DEFAULT_REGISTRY_PATH,
                "sha256": "0" * 64,
                "size_bytes": 1,
            },
            "exact_alpha_attestations": [],
            "coverage_requirements": {
                "minimum_cases": 1,
                "minimum_natural_source_groups": 0,
                "required_primary_categories": {
                    category: 1 for category in categories
                },
                "required_exif_orientations": [1],
                "minimum_aspect_counts": {
                    "square": 1,
                    "portrait": 0,
                    "landscape": 0,
                },
                "minimum_rgba_inputs": 0,
                "minimum_nonopaque_rgba_inputs": 0,
            },
            "quality_gate_requirements": {
                "required_exact_categories": categories,
                "minimum_exact_recomposited_source_groups": 0,
            },
            "licenses": [
                {
                    "id": "fixture-cc0",
                    "spdx": "CC0-1.0",
                    "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                    "source_page": "https://example.invalid/quality-fixture",
                    "evidence_sha256": "1" * 64,
                    "creator": "quality report tests",
                    "attribution": "test fixture",
                    "distribution": "redistributable",
                    "review_status": "approved",
                    "reviewer": "quality report tests",
                    "review_date": "2026-08-08",
                    "provenance_concerns": "none; generated test fixture",
                }
            ],
            "sources": [
                {
                    "id": "fixture-generator",
                    "kind": "generated",
                    "generator_id": "bgd-procedural-v1",
                    "recipe_contract_sha256": "2" * 64,
                }
            ],
            "artifacts": [],
            "cases": [],
        }
        self.ground_truth: dict[str, np.ndarray] = {}
        for case in cases:
            identifier = case["id"]
            alpha = np.zeros((2, 2), dtype=np.uint8)
            self.ground_truth[identifier] = alpha
            encoded = _alpha_png(alpha)
            alpha_path = f"alpha/{identifier}.png"
            materialized = self.cache / alpha_path
            materialized.parent.mkdir(parents=True, exist_ok=True)
            materialized.write_bytes(encoded)
            common = {
                "source": "fixture-generator",
                "license": "fixture-cc0",
                "creator": "quality report tests",
                "source_page": "https://example.invalid/quality-fixture",
                "attribution": "test fixture",
                "width": 2,
                "height": 2,
                "exif_orientation": 1,
            }
            self.manifest["artifacts"].extend(
                [
                    {
                        "id": f"{identifier}.input",
                        "role": "input",
                        "cache_path": f"input/{identifier}.png",
                        "media_type": "image/png",
                        "encoded_format": "png",
                        "mode": "RGB",
                        "sha256": "3" * 64,
                        "size_bytes": 1,
                        **common,
                    },
                    {
                        "id": f"{identifier}.alpha",
                        "role": "alpha",
                        "cache_path": alpha_path,
                        "media_type": "image/png",
                        "encoded_format": "png",
                        "mode": "L",
                        "sha256": _sha256(encoded),
                        "size_bytes": len(encoded),
                        **common,
                    },
                ]
            )
            self.manifest["cases"].append(
                {
                    "id": identifier,
                    "source_group": case["source_group"],
                    "input": f"{identifier}.input",
                    "alpha": f"{identifier}.alpha",
                    "primary_category": case["category"],
                    "tags": ["fixture"],
                    "origin": "generated-procedural",
                    "evidence_tier": case["evidence_tier"],
                    "aspect": "square",
                    "source_mode": "RGB",
                    "source_alpha_nonopaque": False,
                    "target_semantics": "final-output-alpha",
                    "evaluation_regions": ["full-frame"],
                    "human_review_slices": [case["category"]],
                    "generation": {
                        "parameters": {
                            "recipe": "test-only",
                            "width": 2,
                            "height": 2,
                            "seed": 1,
                            "orientation": 1,
                            "input_mode": "RGB",
                        }
                    },
                }
            )

    def set_ground_truth(self, case_id: str, value: int) -> None:
        alpha = np.full((2, 2), value, dtype=np.uint8)
        encoded = _alpha_png(alpha)
        artifact = next(
            item
            for item in self.manifest["artifacts"]
            if item["id"] == f"{case_id}.alpha"
        )
        artifact["sha256"] = _sha256(encoded)
        artifact["size_bytes"] = len(encoded)
        (self.cache / artifact["cache_path"]).write_bytes(encoded)
        self.ground_truth[case_id] = alpha

    def index_document(
        self,
        set_id: str,
        values: dict[str, int | float | np.ndarray],
        *,
        dtype: str = "uint8",
        revision: str = "4" * 40,
        build_profile: str = "release",
        runtime_source_bound: bool = True,
    ) -> tuple[Path, dict[str, Any]]:
        index_root = self.root / set_id
        index_root.mkdir()
        retained_root = index_root / "runner"
        retained_root.mkdir()
        runner_bytes = b"content-addressed qualification runner fixture"
        runner_path = retained_root / "bg-qualification-runner.bin"
        runner_path.write_bytes(runner_bytes)
        runtime_source = (
            {
                "binding": "embedded-build-metadata",
                "kind": "pyke-prebuilt-archive",
                "locator": "https://cdn.pyke.io/fixture.tar.lzma2",
                "revision": "da9b5e364c465de65c49d91e696cd6485270757f",
                "sha256": "8" * 64,
                "build_flags": "feature-set=none; static",
            }
            if runtime_source_bound
            else {
                "binding": "unbound-development",
                "kind": None,
                "locator": None,
                "revision": None,
                "sha256": None,
                "build_flags": None,
            }
        )
        runtime = {
            "engine": "onnxruntime",
            "version": "1.28.0",
            "device": "cpu",
            "queried_build_info": "ORT Build Info: git-branch=rel-1.28.0, git-commit-id=da9b5e3, build type=Release",
            "rust_binding": "ort",
            "rust_binding_version": "2.0.0-rc.13",
            "api_version": 27,
            "linkage": (
                "static" if runtime_source_bound else "unrecorded-development"
            ),
            "execution_provider": "CPUExecutionProvider",
            "device_selection": "explicit-ort-cpu-ep-device",
            "provider_options": {"cpu_arena": True},
            "session_options": {
                "graph_optimization_level": "level3",
                "intra_threads_policy": "logical-cpus-minus-one-clamped-1-8",
                "intra_threads": 4,
            },
            "source": runtime_source,
        }
        build_manifest = {
            "schema_version": 1,
            "application": "bg-destroyer-9000",
            "runner": {
                "crate_name": "bg-qualification",
                "version": "0.1.0",
                "revision": revision,
                "revision_binding": (
                    "unbound-development"
                    if revision == "0" * 40
                    else "embedded-build-revision"
                ),
                "target_triple": "x86_64-unknown-linux-gnu",
                "build_profile": build_profile,
                "rustc_version": "rustc 1.97.1 (fixture)",
                "artifact_sha256": _sha256(runner_bytes),
                "artifact_size_bytes": len(runner_bytes),
            },
            "runtime": runtime,
        }
        build_manifest_bytes = (json.dumps(build_manifest, indent=2) + "\n").encode()
        (retained_root / "runner-build-manifest.json").write_bytes(
            build_manifest_bytes
        )
        rows: list[dict[str, Any]] = []
        for case_id, value in values.items():
            if isinstance(value, np.ndarray):
                array = value
            else:
                array = np.full((2, 2), value)
            if dtype == "float32-le":
                data = np.asarray(array, dtype=np.dtype("<f4")).tobytes()
                suffix = "f32le"
            else:
                data = np.asarray(array, dtype=np.uint8).tobytes()
                suffix = "u8"
            relative_path = f"alpha/{case_id}.{suffix}"
            artifact = index_root / relative_path
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_bytes(data)
            rows.append(
                {
                    "case_id": case_id,
                    "path": relative_path,
                    "sha256": _sha256(data),
                    "size_bytes": len(data),
                    "shape": [int(array.shape[0]), int(array.shape[1])],
                    "dtype": dtype,
                }
            )
        document = {
            "schema_version": 2,
            "prediction_set_id": set_id,
            "model_id": set_id,
            "corpus_id": self.manifest["corpus_id"],
            "corpus_manifest_sha256": self.corpus_manifest_sha256,
            "metric_protocol": PROTOCOL_ID,
            "provenance": {
                "producer": {
                    "application": "bg-destroyer-9000",
                    "version": "0.1.0",
                    "revision": revision,
                },
                "runner": {
                    "artifact_path": "runner/bg-qualification-runner.bin",
                    "artifact_sha256": _sha256(runner_bytes),
                    "artifact_size_bytes": len(runner_bytes),
                    "build_manifest_path": "runner/runner-build-manifest.json",
                    "build_manifest_sha256": _sha256(build_manifest_bytes),
                    "build_manifest_size_bytes": len(build_manifest_bytes),
                    "target_triple": "x86_64-unknown-linux-gnu",
                    "build_profile": build_profile,
                    "rustc_version": "rustc 1.97.1 (fixture)",
                },
                "model": {
                    "artifact_sha256": "5" * 64,
                    "manifest_sha256": "6" * 64,
                },
                "inference": runtime,
                "contracts": {
                    "preprocessing": "bg-inference-oriented-rgb-v2",
                    "postprocessing": "bg-inference-final-alpha-u8-v1",
                },
                "numeric_settings": {"removal_strength": 50},
            },
            "predictions": rows,
        }
        path = index_root / "index.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path, document

    @staticmethod
    def rewrite_index(path: Path, document: dict[str, Any]) -> None:
        path.write_text(json.dumps(document), encoding="utf-8")


class PredictionIndexValidationTests(unittest.TestCase):
    def test_corpus_loader_expands_hash_pinned_catalogs(self) -> None:
        manifest, root_sha256 = load_corpus_manifest(GOLDEN_MANIFEST)
        self.assertEqual(len(manifest["cases"]), 60)
        self.assertEqual(root_sha256, _sha256(GOLDEN_MANIFEST.read_bytes()))
        self.assertEqual(manifest["metric_contract"]["id"], METRIC_CONTRACT_ID)
        self.assertEqual(
            manifest["metric_contract"]["sha256"], METRIC_CONTRACT_SHA256
        )

    def test_index_rejects_unsafe_paths_unknown_fields_and_ambiguous_dtype(self) -> None:
        cases = [
            _case("only-case", "group-a", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            path, document = fixture.index_document(
                "candidate", {"only-case": 0}
            )
            mutations = (
                ("unsafe path", lambda row: row.__setitem__("path", "../escape.u8")),
                ("dtype", lambda row: row.__setitem__("dtype", "float32")),
                ("shape", lambda row: row.__setitem__("shape", [True, 2])),
                ("invalid fields", lambda row: row.__setitem__("notes", "no")),
            )
            for message, mutate in mutations:
                with self.subTest(message=message):
                    changed = copy.deepcopy(document)
                    mutate(changed["predictions"][0])
                    fixture.rewrite_index(path, changed)
                    with self.assertRaisesRegex(QualityReportError, message):
                        load_prediction_index(path)

    def test_index_rejects_duplicate_json_keys_and_reused_artifact_paths(self) -> None:
        cases = [
            _case("case-a", "group-a", "products", "exact-procedural-alpha"),
            _case("case-b", "group-b", "products", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            path, document = fixture.index_document(
                "candidate", {"case-a": 0, "case-b": 0}
            )
            document["predictions"][1]["path"] = document["predictions"][0]["path"]
            fixture.rewrite_index(path, document)
            with self.assertRaisesRegex(QualityReportError, "reuse a path"):
                load_prediction_index(path)

            path.write_text(
                '{"schema_version":1,"schema_version":1}', encoding="utf-8"
            )
            with self.assertRaisesRegex(QualityReportError, "duplicate JSON object key"):
                load_prediction_index(path)

    def test_provenance_is_required_and_rejects_unknown_or_invalid_fields(self) -> None:
        cases = [
            _case("case-a", "group-a", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            path, document = fixture.index_document("candidate", {"case-a": 0})
            mutations = (
                (
                    "missing",
                    lambda value: value["provenance"]["model"].pop(
                        "manifest_sha256"
                    ),
                ),
                (
                    "unexpected",
                    lambda value: value["provenance"]["inference"].__setitem__(
                        "threads", 4
                    ),
                ),
                (
                    "removal_strength",
                    lambda value: value["provenance"]["numeric_settings"].__setitem__(
                        "removal_strength", 50.0
                    ),
                ),
                (
                    "immutable revision hash",
                    lambda value: value["provenance"]["producer"].__setitem__(
                        "revision", "working-tree"
                    ),
                ),
                (
                    "SemVer",
                    lambda value: value["provenance"]["inference"].__setitem__(
                        "version", "1.28"
                    ),
                ),
                (
                    "SHA-256",
                    lambda value: value["provenance"]["model"].__setitem__(
                        "artifact_sha256", "5" * 63
                    ),
                ),
                (
                    "lowercase ASCII",
                    lambda value: value["provenance"]["contracts"].__setitem__(
                        "preprocessing", "Not Typed"
                    ),
                ),
            )
            for message, mutate in mutations:
                with self.subTest(message=message):
                    changed = copy.deepcopy(document)
                    mutate(changed)
                    fixture.rewrite_index(path, changed)
                    with self.assertRaisesRegex(QualityReportError, message):
                        load_prediction_index(path)

    def test_evaluator_rejects_a_prediction_for_another_corpus_revision(self) -> None:
        cases = [
            _case("case-a", "group-a", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document("baseline", {"case-a": 0})
            candidate_path, candidate = fixture.index_document(
                "candidate", {"case-a": 0}
            )
            candidate["corpus_manifest_sha256"] = "8" * 64
            fixture.rewrite_index(candidate_path, candidate)
            with self.assertRaisesRegex(QualityReportError, "pins corpus manifest"):
                evaluate_quality(
                    fixture.manifest,
                    fixture.cache,
                    load_prediction_index(baseline_path),
                    [load_prediction_index(candidate_path)],
                    corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                )

    def test_retained_runner_artifact_tampering_is_rejected(self) -> None:
        cases = [
            _case("case-a", "group-a", "products", "exact-procedural-alpha")
        ]
        for relative_path in (
            "runner/bg-qualification-runner.bin",
            "runner/runner-build-manifest.json",
        ):
            with (
                self.subTest(relative_path=relative_path),
                tempfile.TemporaryDirectory() as temporary,
            ):
                fixture = QualityFixture(Path(temporary), cases)
                index_path, _ = fixture.index_document(
                    "candidate", {"case-a": 0}
                )
                artifact_path = index_path.parent / relative_path
                tampered = bytearray(artifact_path.read_bytes())
                tampered[0] ^= 1
                artifact_path.write_bytes(tampered)

                with self.assertRaisesRegex(
                    QualityReportError,
                    "invalid retained runner evidence.*(?:identity|SHA-256 mismatch)",
                ):
                    load_prediction_index(index_path)

    def test_rehashed_build_manifest_cannot_contradict_index_provenance(self) -> None:
        cases = [
            _case("case-a", "group-a", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            index_path, document = fixture.index_document(
                "candidate", {"case-a": 0}
            )
            manifest_path = (
                index_path.parent / "runner" / "runner-build-manifest.json"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["runner"]["build_profile"] = "debug"
            manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode()
            manifest_path.write_bytes(manifest_bytes)
            document["provenance"]["runner"]["build_manifest_sha256"] = _sha256(
                manifest_bytes
            )
            document["provenance"]["runner"]["build_manifest_size_bytes"] = len(
                manifest_bytes
            )
            fixture.rewrite_index(index_path, document)

            with self.assertRaisesRegex(
                QualityReportError,
                "retained runner build manifest contradicts prediction provenance",
            ):
                load_prediction_index(index_path)


class QualityGateTests(unittest.TestCase):
    def test_absolute_guardrails_block_interior_deletion_and_empty_hallucination(
        self,
    ) -> None:
        cases = [
            _case("opaque", "group-opaque", "products", "exact-procedural-alpha"),
            _case("empty", "group-empty", "empty", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            fixture.set_ground_truth("opaque", 255)
            baseline_path, _ = fixture.index_document(
                "baseline", {"opaque": 0, "empty": 255}
            )
            candidate_path, _ = fixture.index_document(
                "candidate", {"opaque": 100, "empty": 100}
            )
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        comparison = report["candidates"][0]["comparison"]
        self.assertEqual(
            comparison["group_balanced_sad_improvement"]["status"], "passed"
        )
        self.assertEqual(
            comparison["exact_tier_category_regression"]["status"], "passed"
        )
        guardrails = comparison["absolute_alpha_guardrails"]
        self.assertEqual(guardrails["status"], "failed")
        self.assertFalse(
            guardrails["cases"]["opaque"]["checks"]["opaque_recall"]["passed"]
        )
        self.assertFalse(
            guardrails["cases"]["empty"]["checks"]
            ["empty_scene_mean_absolute_error"]["passed"]
        )
        self.assertEqual(report["status"], "failed")

    def test_corpus_status_coverage_and_release_licenses_are_promotion_gates(self) -> None:
        cases = [
            _case("exact", "group-exact", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document("baseline", {"exact": 255})
            candidate_path, _ = fixture.index_document("candidate", {"exact": 0})
            baseline = load_prediction_index(baseline_path)
            candidate = load_prediction_index(candidate_path)
            mutations = {
                "draft-status": lambda manifest: manifest.__setitem__("status", "draft"),
                "failed-coverage": lambda manifest: manifest[
                    "coverage_requirements"
                ].__setitem__("minimum_cases", 2),
                "rejected-license": lambda manifest: manifest["licenses"][0].__setitem__(
                    "review_status", "rejected"
                ),
            }
            for name, mutate in mutations.items():
                with self.subTest(name=name):
                    manifest = copy.deepcopy(fixture.manifest)
                    mutate(manifest)
                    report = evaluate_quality(
                        manifest,
                        fixture.cache,
                        baseline,
                        [candidate],
                        corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                    )
                    self.assertEqual(report["status"], "incomplete")
                    self.assertFalse(report["corpus_release_eligibility"]["passed"])
                    self.assertFalse(
                        report["candidates"][0]["comparison"]
                        ["corpus_release_eligibility"]["eligible"]
                    )

    def test_prediction_sets_must_share_the_pinned_production_profile(self) -> None:
        cases = [
            _case("exact", "group-exact", "products", "exact-procedural-alpha")
        ]
        mutations = {
            "revision": lambda document: document["provenance"]["producer"].__setitem__(
                "revision", "9" * 40
            ),
            "device": lambda document: document["provenance"]["inference"].__setitem__(
                "device", "gpu"
            ),
            "runtime": lambda document: document["provenance"]["inference"].__setitem__(
                "version", "1.29.0"
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                fixture = QualityFixture(Path(temporary), cases)
                baseline_path, _ = fixture.index_document("baseline", {"exact": 255})
                candidate_path, candidate_document = fixture.index_document(
                    "candidate", {"exact": 0}
                )
                mutate(candidate_document)
                fixture.rewrite_index(candidate_path, candidate_document)
                with self.assertRaisesRegex(
                    QualityReportError,
                    "same production|must identify|build manifest",
                ):
                    evaluate_quality(
                        fixture.manifest,
                        fixture.cache,
                        load_prediction_index(baseline_path),
                        [load_prediction_index(candidate_path)],
                        corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                    )

    def test_handcrafted_pipeline_contracts_fail_closed(self) -> None:
        cases = [
            _case("exact", "group-exact", "products", "exact-procedural-alpha")
        ]
        for field, alternate in (
            ("preprocessing", "handcrafted-resize-v1"),
            ("postprocessing", "handcrafted-alpha-v1"),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                fixture = QualityFixture(Path(temporary), cases)
                candidate_path, document = fixture.index_document(
                    "candidate", {"exact": 0}
                )
                document["provenance"]["contracts"][field] = alternate
                fixture.rewrite_index(candidate_path, document)
                with self.assertRaisesRegex(
                    QualityReportError, "exact production qualification pipeline"
                ):
                    load_prediction_index(candidate_path)

    def test_in_memory_indexes_cannot_bypass_pipeline_contract_matching(self) -> None:
        cases = [
            _case("exact", "group-exact", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document("baseline", {"exact": 255})
            candidate_path, _ = fixture.index_document("candidate", {"exact": 0})
            baseline = load_prediction_index(baseline_path)
            candidate = load_prediction_index(candidate_path)
            changed_provenance = copy.deepcopy(candidate.provenance)
            changed_provenance["contracts"]["postprocessing"] = (
                "handcrafted-alpha-v1"
            )
            candidate = replace(candidate, provenance=changed_provenance)
            with self.assertRaisesRegex(
                QualityReportError, "same production preprocessing"
            ):
                evaluate_quality(
                    fixture.manifest,
                    fixture.cache,
                    baseline,
                    [candidate],
                    corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                )

    def test_missing_exact_category_coverage_blocks_promotion(self) -> None:
        cases = [
            _case("exact", "group-exact", "products", "exact-procedural-alpha"),
            _case("estimated", "group-estimated", "fur", "published-estimated-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline", {"exact": 255, "estimated": 0}
            )
            candidate_path, _ = fixture.index_document(
                "candidate", {"exact": 0, "estimated": 0}
            )
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        comparison = report["candidates"][0]["comparison"]
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(comparison["exact_evidence_coverage"]["missing_categories"], ["fur"])
        self.assertFalse(comparison["exact_evidence_coverage"]["eligible"])

    def test_only_exact_tiers_can_pass_the_automatic_gate(self) -> None:
        cases = [
            _case("exact-a1", "group-a", "products", "exact-procedural-alpha"),
            _case("exact-a2", "group-a", "products", "exact-procedural-alpha"),
            _case("exact-b", "group-b", "thin-structures", "exact-procedural-alpha"),
            _case("soft", "group-soft", "products", "published-soft-alpha"),
            _case("estimated", "group-est", "products", "published-estimated-alpha"),
            _case("binary", "group-bin", "products", "published-binary-mask"),
            _case("qualitative", "group-qual", "products", "qualitative-only"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline",
                {
                    **{case["id"]: 255 for case in cases[3:]},
                    "exact-a1": 255,
                    "exact-a2": 255,
                    "exact-b": 64,
                },
            )
            candidate_path, _ = fixture.index_document(
                "candidate",
                {
                    **{case["id"]: 255 for case in cases[3:]},
                    "exact-a1": 0,
                    "exact-a2": 0,
                    "exact-b": 0,
                },
            )
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["metric_contract"]["id"], METRIC_CONTRACT_ID)
        self.assertEqual(
            report["metric_contract"]["sha256"], METRIC_CONTRACT_SHA256
        )
        self.assertEqual(
            report["execution_profile"]["contracts"],
            {
                "preprocessing": "bg-inference-oriented-rgb-v2",
                "postprocessing": "bg-inference-final-alpha-u8-v1",
            },
        )
        self.assertEqual(
            set(report["policy"]["automatic_gate_evidence_tiers"]),
            AUTOMATIC_GATE_EVIDENCE_TIERS,
        )
        candidate = report["candidates"][0]
        self.assertEqual(
            candidate["provenance"]["numeric_settings"]["removal_strength"], 50
        )
        self.assertIn("gradient", candidate["cases"][0]["metrics"])
        self.assertEqual(
            candidate["aggregates"]["all_cases"]["defined_cases"]["gradient"],
            len(cases),
        )
        self.assertLess(
            abs(candidate["aggregates"]["all_cases"]["metrics"]["gradient"]),
            1e-30,
        )
        for dimension in ("source_group", "primary_category", "evidence_tier"):
            for aggregate in candidate["aggregates"][dimension].values():
                self.assertIn("gradient", aggregate["metrics"])
                self.assertEqual(
                    aggregate["defined_cases"]["gradient"],
                    aggregate["case_count"],
                )
        for partition in candidate["aggregates"]["promotion_partitions"].values():
            self.assertIn("gradient", partition["metrics"])
        comparison = candidate["comparison"]
        self.assertEqual(comparison["expected_exact_cases"], 3)
        self.assertEqual(comparison["excluded_non_gating_cases"], 4)
        self.assertEqual(
            comparison["group_balanced_sad_improvement"]["source_group_count"], 2
        )
        # group-a has two cases but contributes the same weight as group-b.
        expected_group_balanced = (0.004 + (4.0 * 64.0 / 255.0 / 1000.0)) / 2.0
        self.assertAlmostEqual(
            comparison["group_balanced_sad_improvement"]
            ["baseline_group_balanced_sad"],
            expected_group_balanced,
        )
        partitions = candidate["aggregates"]["promotion_partitions"]
        self.assertEqual(partitions["automatic_numeric"]["case_count"], 3)
        self.assertEqual(partitions["reported_only"]["case_count"], 4)
        for tier in (
            "published-soft-alpha",
            "published-estimated-alpha",
            "published-binary-mask",
            "qualitative-only",
        ):
            self.assertEqual(
                candidate["aggregates"]["evidence_tier"][tier]["case_count"], 1
            )

    def test_category_regression_fails_even_when_overall_improvement_passes(self) -> None:
        cases = [
            _case("product", "group-product", "products", "exact-procedural-alpha"),
            _case("thin", "group-thin", "thin-structures", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline", {"product": 255, "thin": 100}
            )
            candidate_path, _ = fixture.index_document(
                "candidate", {"product": 0, "thin": 110}
            )
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        comparison = report["candidates"][0]["comparison"]
        self.assertEqual(
            comparison["group_balanced_sad_improvement"]["status"], "passed"
        )
        category_gate = comparison["exact_tier_category_regression"]
        self.assertEqual(category_gate["status"], "failed")
        self.assertGreater(
            category_gate["categories"]["thin-structures"]
            ["candidate_to_baseline_ratio"],
            1.05,
        )
        self.assertEqual(report["status"], "failed")

    def test_category_regression_macro_averages_source_groups(self) -> None:
        cases = [
            _case("a1", "group-a", "products", "exact-procedural-alpha"),
            _case("a2", "group-a", "products", "exact-procedural-alpha"),
            _case("a3", "group-a", "products", "exact-procedural-alpha"),
            _case("b", "group-b", "products", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline", {case["id"]: 100 for case in cases}
            )
            candidate_path, _ = fixture.index_document(
                "candidate", {"a1": 0, "a2": 0, "a3": 0, "b": 255}
            )
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        category = report["candidates"][0]["comparison"]
        category = category["exact_tier_category_regression"]["categories"][
            "products"
        ]
        self.assertEqual(category["paired_cases"], 4)
        self.assertEqual(category["paired_source_groups"], 2)
        self.assertGreater(category["candidate_to_baseline_ratio"], 1.05)
        self.assertEqual(category["status"], "failed")

    def test_zero_baseline_uses_the_fixed_ratio_denominator_floor(self) -> None:
        cases = [
            _case("zero", "group-zero", "empty", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document("baseline", {"zero": 0})
            candidate_path, _ = fixture.index_document("candidate", {"zero": 1})
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        improvement = report["candidates"][0]["comparison"]
        improvement = improvement["group_balanced_sad_improvement"]
        self.assertEqual(improvement["denominator_floor"], 1e-6)
        self.assertEqual(improvement["candidate_sad_threshold"], 0.8e-6)
        self.assertEqual(improvement["status"], "failed")

    def test_float32_predictions_cannot_claim_the_final_uint8_contract(self) -> None:
        cases = [
            _case("float-case", "group-float", "products", "exact-procedural-alpha")
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline", {"float-case": 0.5}, dtype="float32-le"
            )
            candidate_path, _ = fixture.index_document(
                "candidate", {"float-case": 0.0}, dtype="float32-le"
            )
            for path in (baseline_path, candidate_path):
                with self.assertRaisesRegex(
                    QualityReportError, "dtype must be uint8.*production contract"
                ):
                    load_prediction_index(path)

    def test_nonbaseline_strength_is_diagnostic_but_ineligible_for_promotion(self) -> None:
        cases = [
            _case("strength", "group-strength", "products", "exact-procedural-alpha")
        ]
        for changed_set in ("baseline", "candidate"):
            with self.subTest(changed_set=changed_set), tempfile.TemporaryDirectory() as temporary:
                fixture = QualityFixture(Path(temporary), cases)
                baseline_path, baseline_document = fixture.index_document(
                    "baseline", {"strength": 255}
                )
                candidate_path, candidate_document = fixture.index_document(
                    "candidate", {"strength": 0}
                )
                changed_document = (
                    baseline_document if changed_set == "baseline" else candidate_document
                )
                changed_document["provenance"]["numeric_settings"][
                    "removal_strength"
                ] = 25
                changed_path = (
                    baseline_path if changed_set == "baseline" else candidate_path
                )
                fixture.rewrite_index(changed_path, changed_document)
                report = evaluate_quality(
                    fixture.manifest,
                    fixture.cache,
                    load_prediction_index(baseline_path),
                    [load_prediction_index(candidate_path)],
                    corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                )

            self.assertEqual(report["status"], "incomplete")
            candidate = report["candidates"][0]
            self.assertEqual(candidate["evaluation_status"], "complete")
            comparison = candidate["comparison"]
            self.assertEqual(comparison["status"], "incomplete")
            strength = comparison["removal_strength_eligibility"]
            self.assertFalse(strength["eligible"])
            self.assertEqual(strength[changed_set], 25)
            self.assertTrue(
                comparison["group_balanced_sad_improvement"]["observed_passed"]
            )


class HumanReviewPromotionTests(unittest.TestCase):
    @staticmethod
    def _passing_fixture(
        root: Path,
    ) -> tuple[QualityFixture, Any, Any]:
        cases = [
            _case("hair", "group-hair", "portrait-hair", "exact-procedural-alpha"),
            _case("fur", "group-fur", "fur", "exact-procedural-alpha"),
            _case("thin", "group-thin", "thin-structures", "exact-procedural-alpha"),
            _case("empty", "group-empty", "empty", "exact-procedural-alpha"),
        ]
        fixture = QualityFixture(root, cases)
        baseline_path, _ = fixture.index_document(
            "baseline", {case["id"]: 255 for case in cases}
        )
        candidate_path, _ = fixture.index_document(
            "candidate", {case["id"]: 0 for case in cases}
        )
        return (
            fixture,
            load_prediction_index(baseline_path),
            load_prediction_index(candidate_path),
        )

    def test_numeric_pass_is_not_promotion_until_bound_human_review_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture, baseline, candidate = self._passing_fixture(root)
            numeric_only = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                baseline,
                [candidate],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

            review_document = _human_review_document(fixture, candidate)
            review_path = root / "human-review.json"
            review_path.write_text(json.dumps(review_document), encoding="utf-8")
            reviewed = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                baseline,
                [candidate],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                human_review_attestations=[
                    load_human_review_attestation(review_path)
                ],
            )

            review_document["review"]["dispositions"][1][
                "disposition"
            ] = "failed"
            review_path.write_text(json.dumps(review_document), encoding="utf-8")
            rejected = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                baseline,
                [candidate],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                human_review_attestations=[
                    load_human_review_attestation(review_path)
                ],
            )

        self.assertEqual(numeric_only["status"], "passed")
        self.assertEqual(numeric_only["numeric_status"], "passed")
        self.assertEqual(numeric_only["status_scope"], "numeric-only")
        self.assertEqual(
            numeric_only["promotion_eligibility"]["status"], "incomplete"
        )
        self.assertFalse(numeric_only["promotion_eligibility"]["eligible"])
        self.assertEqual(
            numeric_only["candidates"][0]["human_review"]["status"],
            "incomplete",
        )

        self.assertEqual(reviewed["numeric_status"], "passed")
        self.assertEqual(reviewed["promotion_eligibility"]["status"], "passed")
        self.assertTrue(reviewed["promotion_eligibility"]["eligible"])
        reviewed_candidate = reviewed["candidates"][0]
        self.assertEqual(reviewed_candidate["human_review"]["status"], "passed")
        self.assertEqual(
            reviewed_candidate["promotion_eligibility"]["status"], "passed"
        )

        self.assertEqual(rejected["numeric_status"], "passed")
        self.assertEqual(rejected["promotion_eligibility"]["status"], "failed")
        self.assertFalse(rejected["promotion_eligibility"]["eligible"])

    def test_unbound_development_revision_cannot_be_promoted(self) -> None:
        cases = [
            _case("hair", "group-hair", "portrait-hair", "exact-procedural-alpha"),
            _case("fur", "group-fur", "fur", "exact-procedural-alpha"),
            _case("thin", "group-thin", "thin-structures", "exact-procedural-alpha"),
            _case("empty", "group-empty", "empty", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = QualityFixture(root, cases)
            indexes: list[Any] = []
            for set_id, value in (("baseline", 255), ("candidate", 0)):
                path, document = fixture.index_document(
                    set_id,
                    {case["id"]: value for case in cases},
                    revision="0" * 40,
                )
                fixture.rewrite_index(path, document)
                indexes.append(load_prediction_index(path))
            baseline, candidate = indexes
            review_document = _human_review_document(fixture, candidate)
            review_path = root / "human-review.json"
            review_path.write_text(json.dumps(review_document), encoding="utf-8")

            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                baseline,
                [candidate],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                human_review_attestations=[
                    load_human_review_attestation(review_path)
                ],
            )

        candidate_report = report["candidates"][0]
        self.assertEqual(candidate_report["numeric_status"], "passed")
        self.assertEqual(candidate_report["human_review"]["status"], "passed")
        self.assertEqual(
            candidate_report["promotion_eligibility"]["status"], "incomplete"
        )
        self.assertFalse(
            candidate_report["promotion_eligibility"]["producer_revision_bound"]
        )
        self.assertIn(
            "unbound-development",
            " ".join(candidate_report["promotion_eligibility"]["reasons"]),
        )

    def test_unbound_runtime_or_debug_runner_cannot_be_promoted(self) -> None:
        cases = [
            _case("hair", "group-hair", "portrait-hair", "exact-procedural-alpha"),
            _case("fur", "group-fur", "fur", "exact-procedural-alpha"),
            _case("thin", "group-thin", "thin-structures", "exact-procedural-alpha"),
            _case("empty", "group-empty", "empty", "exact-procedural-alpha"),
        ]
        scenarios: tuple[tuple[str, dict[str, Any], str, str], ...] = (
            (
                "unbound-runtime",
                {"runtime_source_bound": False},
                "runtime_source_bound",
                "ONNX Runtime source/archive/build metadata is unbound",
            ),
            (
                "debug-runner",
                {"build_profile": "debug"},
                "release_runner",
                "release-profile qualification runner",
            ),
        )
        for name, index_options, eligibility_field, expected_reason in scenarios:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                fixture = QualityFixture(root, cases)
                baseline_path, _ = fixture.index_document(
                    "baseline",
                    {case["id"]: 255 for case in cases},
                    **index_options,
                )
                candidate_path, _ = fixture.index_document(
                    "candidate",
                    {case["id"]: 0 for case in cases},
                    **index_options,
                )
                baseline = load_prediction_index(baseline_path)
                candidate = load_prediction_index(candidate_path)
                review_document = _human_review_document(fixture, candidate)
                review_path = root / "human-review.json"
                review_path.write_text(
                    json.dumps(review_document), encoding="utf-8"
                )

                report = evaluate_quality(
                    fixture.manifest,
                    fixture.cache,
                    baseline,
                    [candidate],
                    corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                    human_review_attestations=[
                        load_human_review_attestation(review_path)
                    ],
                )

            candidate_report = report["candidates"][0]
            self.assertEqual(candidate_report["numeric_status"], "passed")
            self.assertEqual(candidate_report["human_review"]["status"], "passed")
            eligibility = candidate_report["promotion_eligibility"]
            self.assertEqual(eligibility["status"], "incomplete")
            self.assertFalse(eligibility[eligibility_field])
            self.assertIn(expected_reason, " ".join(eligibility["reasons"]))

    def test_mismatched_or_unknown_review_targets_fail_the_report_contract(self) -> None:
        mutations = {
            "bound model": lambda document: document["subject"][
                "candidate"
            ].__setitem__("model_artifact_sha256", "9" * 64),
            "unknown candidate": lambda document: document["subject"][
                "candidate"
            ].__setitem__("prediction_set_id", "unknown-candidate"),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                fixture, baseline, candidate = self._passing_fixture(root)
                review_document = _human_review_document(fixture, candidate)
                mutate(review_document)
                review_path = root / "human-review.json"
                review_path.write_text(json.dumps(review_document), encoding="utf-8")
                with self.assertRaisesRegex(
                    QualityReportError, "invalid human-review|unknown candidate"
                ):
                    evaluate_quality(
                        fixture.manifest,
                        fixture.cache,
                        baseline,
                        [candidate],
                        corpus_manifest_sha256=fixture.corpus_manifest_sha256,
                        human_review_attestations=[
                            load_human_review_attestation(review_path)
                        ],
                    )


class IncompleteReportTests(unittest.TestCase):
    def test_typed_case_errors_continue_and_prevent_promotion(self) -> None:
        cases = [
            _case("valid", "group-a", "products", "exact-procedural-alpha"),
            _case("bad-hash", "group-b", "products", "exact-procedural-alpha"),
            _case("bad-shape", "group-c", "products", "exact-procedural-alpha"),
            _case("bad-size", "group-d", "products", "exact-procedural-alpha"),
            _case("missing", "group-e", "products", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline", {case["id"]: 255 for case in cases}
            )
            candidate_path, document = fixture.index_document(
                "candidate",
                {
                    "valid": np.zeros((2, 2), dtype=np.uint8),
                    "bad-hash": np.zeros((2, 2), dtype=np.uint8),
                    "bad-shape": np.zeros((2, 2), dtype=np.uint8),
                    "bad-size": np.zeros((2, 2), dtype=np.uint8),
                },
            )
            rows = {row["case_id"]: row for row in document["predictions"]}
            rows["bad-hash"]["sha256"] = "0" * 64
            rows["bad-shape"]["shape"] = [1, 4]
            rows["bad-size"]["size_bytes"] -= 1
            fixture.rewrite_index(candidate_path, document)
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        self.assertEqual(report["status"], "incomplete")
        candidate = report["candidates"][0]
        self.assertEqual(candidate["status"], "incomplete")
        self.assertEqual(candidate["evaluation_status"], "incomplete")
        self.assertEqual(candidate["counts"]["evaluated_cases"], 1)
        self.assertEqual(candidate["counts"]["case_errors"], 4)
        errors = {
            case["case_id"]: case["error"]["code"]
            for case in candidate["cases"]
            if case["status"] == "error"
        }
        self.assertEqual(
            errors,
            {
                "bad-hash": "prediction-hash-mismatch",
                "bad-shape": "prediction-shape-mismatch",
                "bad-size": "prediction-byte-count-mismatch",
                "missing": "prediction-missing",
            },
        )
        comparison = candidate["comparison"]
        self.assertEqual(comparison["status"], "incomplete")
        self.assertEqual(
            comparison["group_balanced_sad_improvement"]["status"], "incomplete"
        )

    def test_ground_truth_identity_failure_is_per_case_and_other_cases_run(self) -> None:
        cases = [
            _case("good", "group-good", "products", "exact-procedural-alpha"),
            _case("corrupt", "group-bad", "products", "exact-procedural-alpha"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            fixture = QualityFixture(Path(temporary), cases)
            baseline_path, _ = fixture.index_document(
                "baseline", {"good": 255, "corrupt": 255}
            )
            candidate_path, _ = fixture.index_document(
                "candidate", {"good": 0, "corrupt": 0}
            )
            (fixture.cache / "alpha" / "corrupt.png").write_bytes(b"changed")
            report = evaluate_quality(
                fixture.manifest,
                fixture.cache,
                load_prediction_index(baseline_path),
                [load_prediction_index(candidate_path)],
                corpus_manifest_sha256=fixture.corpus_manifest_sha256,
            )

        for run in (report["baseline"], report["candidates"][0]):
            self.assertEqual(run["counts"]["evaluated_cases"], 1)
            corrupt = next(case for case in run["cases"] if case["case_id"] == "corrupt")
            self.assertEqual(
                corrupt["error"]["code"], "ground-truth-size-mismatch"
            )


if __name__ == "__main__":
    unittest.main()
