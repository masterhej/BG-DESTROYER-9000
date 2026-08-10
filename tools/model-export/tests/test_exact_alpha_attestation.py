from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from export_tools.corpus import (
    CorpusError,
    load_manifest,
    quality_evidence_report,
    validate_manifest,
)
from export_tools.exact_alpha_attestation import (
    DEFAULT_REGISTRY_PATH,
    REGISTRY_ID,
    ExactAlphaAttestationError,
    attestation_sha256,
    decode_registry,
    load_bound_registry,
)
from export_tools.metric_contract import (
    METRIC_CONTRACT_ID,
    METRIC_CONTRACT_PATH,
    METRIC_CONTRACT_SHA256,
    METRIC_CONTRACT_SIZE_BYTES,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
GOLDEN_ROOT = REPOSITORY_ROOT / "quality" / "golden" / "v1"
MANIFEST_PATH = GOLDEN_ROOT / "manifest.json"
REGISTRY_PATH = GOLDEN_ROOT / DEFAULT_REGISTRY_PATH
COMPOSITOR_CONTRACT_SHA256 = (
    "8ab1d5297fa14b9329fc2774e00c70ffd9e17e2a1e82be1c921eb6ca194d8706"
)


def _parameters_sha256(parameters: dict[str, Any]) -> str:
    encoded = json.dumps(
        parameters,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _synthetic_exact_manifest() -> dict[str, Any]:
    parameters = {
        "max_foreground_side": 4,
        "aspect": "square",
        "canvas_scale_percent": 100,
        "align_x": 0.0,
        "align_y": 0.0,
        "background": "studio-cool",
        "seed": 17,
    }
    foreground = {
        "artifact_id": "synthetic-foreground",
        "source_id": "synthetic-foreground-source",
        "sha256": "3" * 64,
        "size_bytes": 101,
        "width": 4,
        "height": 4,
        "mode": "RGBA",
        "exif_orientation": 1,
    }
    result_alpha = {
        "artifact_id": "synthetic.alpha",
        "sha256": "5" * 64,
        "size_bytes": 103,
        "width": 4,
        "height": 4,
        "mode": "L",
    }
    attestation = {
        "schema_version": 1,
        "attestation_id": "synthetic-products-exact-v1",
        "case_id": "synthetic-products",
        "source_group": "synthetic-products-source",
        "foreground_artifact": foreground,
        "result_alpha_artifact": result_alpha,
        "source_alpha_derivation": {
            "method": "deterministic-vector-coverage",
            "output_semantics": "exact-straight-alpha-object-coverage",
            "tool": {
                "name": "Open Vector Rasterizer",
                "version": "1.4.2",
                "immutable_revision": "6" * 40,
                "artifact_sha256": "7" * 64,
                "source_url": (
                    "https://codeberg.org/bgd-fixtures/vector-rasterizer/"
                    f"src/commit/{'6' * 40}"
                ),
            },
            "recipe_sha256": "8" * 64,
        },
        "corpus_derivation": {
            "method": "source-alpha-through-pinned-compositor",
            "compositor_id": "bgd-linear-composite-v1",
            "recipe_contract_sha256": COMPOSITOR_CONTRACT_SHA256,
            "parameters_sha256": _parameters_sha256(parameters),
        },
        "source_provenance": {
            "creator": "Synthetic Fixture Studio",
            "source_page": (
                "https://assets.bgd-fixtures.test/source/synthetic-products/"
                f"revision/{'1' * 40}"
            ),
            "immutable_source_revision": "1" * 40,
            "provenance_evidence_sha256": "9" * 64,
            "license_id": "synthetic-fixture-cc0",
            "license_spdx": "CC0-1.0",
            "license_evidence_sha256": "a" * 64,
            "independence_statement": (
                "The source asset was created as deterministic vector geometry before "
                "this corpus case existed. Its coverage channel is emitted directly by "
                "the pinned rasterizer and was not inferred from the composited RGB image."
            ),
        },
        "review": {
            "reviewer_name": "Alex Rivera",
            "reviewer_affiliation": "Independent Imaging Laboratory",
            "reviewer_contact": "mailto:alex.rivera@audit.test",
            "independent_of_source_creator": True,
            "review_date": "2026-08-09",
            "disposition": "approved-exact-ground-truth",
            "exactness_basis": (
                "I inspected the immutable vector recipe, rasterizer source revision, "
                "tool artifact hash, and emitted straight-alpha pixels. The foreground "
                "coverage is generated analytically from vector geometry, not estimated "
                "from color. I also independently reproduced the source alpha and verified "
                "that the pinned corpus compositor parameters produce the declared grayscale "
                "alpha artifact without any learned or hand-painted segmentation step."
            ),
        },
    }
    record_hash = attestation_sha256(attestation)
    common = {
        "license": "synthetic-fixture-cc0",
        "creator": "Synthetic Fixture Studio",
        "source_page": attestation["source_provenance"]["source_page"],
        "attribution": "Synthetic Fixture Studio; exact vector coverage dedicated to CC0.",
        "width": 4,
        "height": 4,
        "exif_orientation": 1,
    }
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "corpus_id": "exact-alpha-fixture",
        "status": "release-candidate",
        "metric_protocol": METRIC_CONTRACT_ID,
        "metric_contract": {
            "id": METRIC_CONTRACT_ID,
            "protocol_id": METRIC_CONTRACT_ID,
            "path": METRIC_CONTRACT_PATH,
            "sha256": METRIC_CONTRACT_SHA256,
            "size_bytes": METRIC_CONTRACT_SIZE_BYTES,
        },
        "exact_alpha_attestation_registry": {
            "id": REGISTRY_ID,
            "path": DEFAULT_REGISTRY_PATH,
            "sha256": "b" * 64,
            "size_bytes": 1,
        },
        "exact_alpha_attestations": [attestation],
        "catalogs": [],
        "coverage_requirements": {
            "minimum_cases": 1,
            "minimum_natural_source_groups": 1,
            "required_primary_categories": {"products": 1},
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
            "required_exact_categories": ["products"],
            "minimum_exact_recomposited_source_groups": 1,
        },
        "licenses": [
            {
                "id": "synthetic-fixture-cc0",
                "spdx": "CC0-1.0",
                "license_url": (
                    "https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt"
                ),
                "source_page": attestation["source_provenance"]["source_page"],
                "evidence_sha256": "a" * 64,
                "creator": "Synthetic Fixture Studio",
                "attribution": "Synthetic Fixture Studio, CC0-1.0.",
                "distribution": "redistributable",
                "review_status": "approved",
                "reviewer": "Jordan Kim",
                "review_date": "2026-08-09",
                "provenance_concerns": (
                    "Deterministic vector geometry and analytic coverage were reviewed; "
                    "no inferred matte or photographic segmentation is involved."
                ),
            }
        ],
        "sources": [
            {
                "id": "bgd-linear-composite-v1",
                "kind": "generated",
                "generator_id": "bgd-linear-composite-v1",
                "recipe_contract_sha256": COMPOSITOR_CONTRACT_SHA256,
            },
            {
                "id": "synthetic-foreground-source",
                "kind": "https-file",
                "url": (
                    "https://assets.bgd-fixtures.test/source/synthetic-products/"
                    "foreground.png"
                ),
                "sha256": "3" * 64,
                "size_bytes": 101,
                "upstream_sha1": "1" * 40,
            },
        ],
        "artifacts": [
            {
                "id": "synthetic-foreground",
                "role": "foreground",
                "source": "synthetic-foreground-source",
                "cache_path": "remote/synthetic-foreground.png",
                "media_type": "image/png",
                "encoded_format": "png",
                "mode": "RGBA",
                "sha256": "3" * 64,
                "size_bytes": 101,
                **common,
            },
            {
                "id": "synthetic.input",
                "role": "input",
                "source": "bgd-linear-composite-v1",
                "cache_path": "generated/inputs/synthetic.png",
                "media_type": "image/png",
                "encoded_format": "png",
                "mode": "RGB",
                "sha256": "4" * 64,
                "size_bytes": 102,
                **common,
            },
            {
                "id": "synthetic.alpha",
                "role": "alpha",
                "source": "bgd-linear-composite-v1",
                "cache_path": "generated/alpha/synthetic.png",
                "media_type": "image/png",
                "encoded_format": "png",
                "mode": "L",
                "sha256": "5" * 64,
                "size_bytes": 103,
                **common,
            },
        ],
        "cases": [
            {
                "id": "synthetic-products",
                "source_group": "synthetic-products-source",
                "input": "synthetic.input",
                "alpha": "synthetic.alpha",
                "primary_category": "products",
                "tags": ["synthetic-vector"],
                "origin": "generated-composite",
                "evidence_tier": "exact-recomposited-alpha",
                "aspect": "square",
                "source_mode": "RGB",
                "source_alpha_nonopaque": False,
                "target_semantics": "final-output-alpha",
                "evaluation_regions": ["full-frame"],
                "human_review_slices": ["products"],
                "composition": {
                    "foreground": "synthetic-foreground",
                    "parameters": parameters,
                },
                "ground_truth_attestation": {
                    "registry_id": REGISTRY_ID,
                    "attestation_id": attestation["attestation_id"],
                    "sha256": record_hash,
                },
            }
        ],
    }
    return manifest


class ExactAlphaAttestationTests(unittest.TestCase):
    def test_checked_in_empty_registry_is_content_addressed(self) -> None:
        raw_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        loaded = load_bound_registry(
            GOLDEN_ROOT, raw_manifest["exact_alpha_attestation_registry"]
        )
        self.assertEqual(loaded.attestations, [])
        self.assertEqual(loaded.binding.registry_id, REGISTRY_ID)
        self.assertEqual(load_manifest(MANIFEST_PATH)["exact_alpha_attestations"], [])

    def test_strict_synthetic_exact_recomposition_passes(self) -> None:
        manifest = _synthetic_exact_manifest()
        validate_manifest(manifest)
        evidence = quality_evidence_report(manifest)
        self.assertTrue(evidence["passed"])
        self.assertEqual(
            evidence["checks"]["minimum_exact_recomposited_source_groups"][
                "actual"
            ],
            1,
        )

    def test_changed_record_and_cross_case_reuse_fail_closed(self) -> None:
        changed = _synthetic_exact_manifest()
        changed["exact_alpha_attestations"][0]["review"]["exactness_basis"] += (
            " Additional verified detail."
        )
        with self.assertRaisesRegex(CorpusError, "record hash mismatch"):
            validate_manifest(changed)

        reused = _synthetic_exact_manifest()
        reused["exact_alpha_attestations"][0]["case_id"] = "different-case"
        reused["cases"][0]["ground_truth_attestation"]["sha256"] = (
            attestation_sha256(reused["exact_alpha_attestations"][0])
        )
        with self.assertRaisesRegex(CorpusError, "cannot reuse attestation"):
            validate_manifest(reused)

        mismatched_artifact = _synthetic_exact_manifest()
        mismatched_artifact["exact_alpha_attestations"][0]["foreground_artifact"][
            "sha256"
        ] = "c" * 64
        mismatched_artifact["cases"][0]["ground_truth_attestation"]["sha256"] = (
            attestation_sha256(mismatched_artifact["exact_alpha_attestations"][0])
        )
        with self.assertRaisesRegex(CorpusError, "foreground identity"):
            validate_manifest(mismatched_artifact)

    def test_published_estimated_provenance_cannot_be_attested_as_exact(self) -> None:
        manifest = _synthetic_exact_manifest()
        manifest["licenses"][0]["provenance_concerns"] = (
            "The published alpha is an estimated matte and not independently captured "
            "ground truth."
        )
        with self.assertRaisesRegex(CorpusError, "disqualifies exact alpha"):
            validate_manifest(manifest)

    def test_placeholders_future_dates_duplicates_and_unknown_fields_are_rejected(
        self,
    ) -> None:
        base = _synthetic_exact_manifest()["exact_alpha_attestations"][0]
        mutations = {
            "placeholder": lambda value: value["review"].__setitem__(
                "reviewer_name", "Example Reviewer"
            ),
            "nonfuture": lambda value: value["review"].__setitem__(
                "review_date", (date.today() + timedelta(days=1)).isoformat()
            ),
            "invalid fields": lambda value: value.__setitem__("notes", "extra"),
        }
        for message, mutate in mutations.items():
            with self.subTest(message=message):
                changed = copy.deepcopy(base)
                mutate(changed)
                registry = {
                    "schema_version": 1,
                    "registry_id": REGISTRY_ID,
                    "record_hash_contract": "bgd-canonical-json-v1",
                    "attestations": [changed],
                }
                with self.assertRaisesRegex(ExactAlphaAttestationError, message):
                    decode_registry(json.dumps(registry).encode(), label="mutation")

        duplicate_registry = {
            "schema_version": 1,
            "registry_id": REGISTRY_ID,
            "record_hash_contract": "bgd-canonical-json-v1",
            "attestations": [base, copy.deepcopy(base)],
        }
        with self.assertRaisesRegex(ExactAlphaAttestationError, "duplicate"):
            decode_registry(json.dumps(duplicate_registry).encode(), label="duplicate")

        duplicate_key = REGISTRY_PATH.read_text(encoding="utf-8").replace(
            '"schema_version": 1,',
            '"schema_version": 1,\n  "schema_version": 1,',
            1,
        )
        with self.assertRaisesRegex(ExactAlphaAttestationError, "duplicate"):
            decode_registry(duplicate_key.encode("utf-8"), label="duplicate key")

    def test_registry_rejects_changed_bytes_traversal_and_symlinks(self) -> None:
        raw_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        binding = raw_manifest["exact_alpha_attestation_registry"]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            changed = REGISTRY_PATH.read_bytes().replace(
                b'"schema_version": 1', b'"schema_version": 2'
            )
            self.assertEqual(len(changed), binding["size_bytes"])
            (root / DEFAULT_REGISTRY_PATH).write_bytes(changed)
            with self.assertRaisesRegex(ExactAlphaAttestationError, "hash mismatch"):
                load_bound_registry(root, binding)

        unsafe = copy.deepcopy(binding)
        unsafe["path"] = "../exact-alpha-attestations.json"
        with self.assertRaisesRegex(ExactAlphaAttestationError, "unsafe path"):
            load_bound_registry(GOLDEN_ROOT, unsafe)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target.json"
            target.write_bytes(REGISTRY_PATH.read_bytes())
            try:
                (root / DEFAULT_REGISTRY_PATH).symlink_to(target)
            except OSError as error:
                self.skipTest(f"file symlinks unavailable: {error}")
            with self.assertRaisesRegex(
                ExactAlphaAttestationError, "must not use symlinks"
            ):
                load_bound_registry(root, binding)


if __name__ == "__main__":
    unittest.main()
