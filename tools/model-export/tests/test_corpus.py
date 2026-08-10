from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

from export_tools.compositor import compose_foreground
from export_tools.corpus import (
    CorpusError,
    _SameOriginHttpsRedirectHandler,
    _zip_member_bytes,
    _validate_contact,
    audit_repository_media,
    coverage_report,
    license_report,
    load_manifest,
    materialize,
    quality_evidence_report,
    require_external_cache,
    sha256_bytes,
    sha256_file,
    validate_manifest,
    verify_materialized,
)
from export_tools.generator import GenerationError, canonical_png, generate_pair
from export_tools.orientation import decode_oriented_image


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.json"
SCHEMA_PATH = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.schema.json"
CONTRACT_PATH = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "generator-contract.json"
METRIC_CONTRACT_PATH = (
    REPOSITORY_ROOT / "quality" / "golden" / "v1" / "metric-contract.json"
)
METRIC_CONTRACT_SCHEMA_PATH = (
    REPOSITORY_ROOT
    / "quality"
    / "golden"
    / "v1"
    / "metric-contract.schema.json"
)
EXACT_ALPHA_REGISTRY_PATH = (
    REPOSITORY_ROOT
    / "quality"
    / "golden"
    / "v1"
    / "exact-alpha-attestations.json"
)
EXACT_ALPHA_REGISTRY_SCHEMA_PATH = (
    REPOSITORY_ROOT
    / "quality"
    / "golden"
    / "v1"
    / "exact-alpha-attestations.schema.json"
)
COMPOSITOR_CONTRACT_PATH = (
    REPOSITORY_ROOT / "quality" / "golden" / "v1" / "compositor-contract.json"
)
COMMONS_AUDIT_PATH = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "commons-audit.json"
COMMONS_AUDIT_SUPPLEMENT_PATH = (
    REPOSITORY_ROOT
    / "quality"
    / "golden"
    / "v1"
    / "commons-audit-supplement.json"
)
COMMONS_CATALOG_PATH = (
    REPOSITORY_ROOT / "quality" / "golden" / "v1" / "commons-catalog.json"
)


class CorpusManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = load_manifest(MANIFEST_PATH)

    def test_checked_in_draft_meets_all_structural_coverage_requirements(self) -> None:
        report = coverage_report(self.manifest)
        self.assertTrue(report["passed"])
        self.assertEqual(report["checks"]["minimum_cases"]["actual"], 60)
        self.assertTrue(report["checks"]["minimum_cases"]["passed"])
        self.assertEqual(
            report["checks"]["minimum_natural_source_groups"]["actual"], 40
        )
        self.assertTrue(
            report["checks"]["minimum_natural_source_groups"]["passed"]
        )
        self.assertEqual(
            report["checks"]["required_exif_orientations"]["actual"],
            list(range(1, 9)),
        )
        self.assertEqual(report["checks"]["aspect:square"]["actual"], 20)
        self.assertEqual(report["checks"]["aspect:portrait"]["actual"], 20)
        self.assertEqual(report["checks"]["aspect:landscape"]["actual"], 20)
        failed = [name for name, check in report["checks"].items() if not check["passed"]]
        self.assertEqual(failed, [])

    def test_checked_in_license_status_blocks_release_until_human_review(self) -> None:
        self.assertTrue(license_report(self.manifest, mode="development")["passed"])
        release = license_report(self.manifest, mode="release")
        self.assertFalse(release["passed"])
        pending = [
            identifier
            for identifier, check in release["checks"].items()
            if check["review_status"] == "pending"
        ]
        self.assertEqual(len(pending), 39)

    def test_checked_in_exact_evidence_is_explicitly_incomplete(self) -> None:
        report = quality_evidence_report(self.manifest)
        self.assertFalse(report["passed"])
        category_check = report["checks"]["required_exact_categories"]
        self.assertEqual(
            category_check["missing"],
            ["fur", "portrait-hair", "products", "thin-structures"],
        )
        group_check = report["checks"][
            "minimum_exact_recomposited_source_groups"
        ]
        self.assertEqual(group_check["actual"], 0)
        self.assertEqual(group_check["required"], 8)

    def test_schema_and_generator_contract_are_valid_json(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        metric_contract = json.loads(
            METRIC_CONTRACT_PATH.read_text(encoding="utf-8")
        )
        metric_contract_schema = json.loads(
            METRIC_CONTRACT_SCHEMA_PATH.read_text(encoding="utf-8")
        )
        exact_alpha_registry = json.loads(
            EXACT_ALPHA_REGISTRY_PATH.read_text(encoding="utf-8")
        )
        exact_alpha_registry_schema = json.loads(
            EXACT_ALPHA_REGISTRY_SCHEMA_PATH.read_text(encoding="utf-8")
        )
        compositor_contract = json.loads(
            COMPOSITOR_CONTRACT_PATH.read_text(encoding="utf-8")
        )
        audit = json.loads(COMMONS_AUDIT_PATH.read_text(encoding="utf-8"))
        audit_supplement = json.loads(
            COMMONS_AUDIT_SUPPLEMENT_PATH.read_text(encoding="utf-8")
        )
        catalog = json.loads(COMMONS_CATALOG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(contract["generator_id"], "bgd-procedural-v1")
        self.assertEqual(metric_contract["contract_id"], "bgd-alpha-quality-v1")
        self.assertEqual(
            metric_contract_schema["properties"]["contract_id"]["const"],
            "bgd-alpha-quality-v1",
        )
        self.assertEqual(exact_alpha_registry["attestations"], [])
        self.assertEqual(
            exact_alpha_registry_schema["properties"]["registry_id"]["const"],
            "bgd-exact-alpha-attestations-v1",
        )
        self.assertEqual(
            compositor_contract["compositor_id"], "bgd-linear-composite-v1"
        )
        self.assertEqual(len(audit["sources"]), 20)
        self.assertEqual(len(audit_supplement["sources"]), 19)
        self.assertEqual(len(catalog["sources"]), 39)
        self.assertEqual(len(catalog["cases"]), 39)
        generated_sources = {
            item["generator_id"]: item
            for item in self.manifest["sources"]
            if item["kind"] == "generated"
        }
        for generator_id, path in (
            ("bgd-procedural-v1", CONTRACT_PATH),
            ("bgd-linear-composite-v1", COMPOSITOR_CONTRACT_PATH),
        ):
            contract_hash, _ = sha256_file(path)
            self.assertEqual(
                generated_sources[generator_id]["recipe_contract_sha256"],
                contract_hash,
            )
        catalog_hash, _ = sha256_file(COMMONS_CATALOG_PATH)
        self.assertEqual(self.manifest["catalogs"][0]["sha256"], catalog_hash)
        metric_contract_hash, metric_contract_size = sha256_file(
            METRIC_CONTRACT_PATH
        )
        self.assertEqual(
            self.manifest["metric_contract"]["sha256"], metric_contract_hash
        )
        self.assertEqual(
            self.manifest["metric_contract"]["size_bytes"], metric_contract_size
        )
        registry_hash, registry_size = sha256_file(EXACT_ALPHA_REGISTRY_PATH)
        self.assertEqual(
            self.manifest["exact_alpha_attestation_registry"]["sha256"],
            registry_hash,
        )
        self.assertEqual(
            self.manifest["exact_alpha_attestation_registry"]["size_bytes"],
            registry_size,
        )
        audit_hashes = {
            item["audit_id"]: item["sha256"] for item in catalog["source_audits"]
        }
        for audit_path, audit_document in (
            (COMMONS_AUDIT_PATH, audit),
            (COMMONS_AUDIT_SUPPLEMENT_PATH, audit_supplement),
        ):
            audit_hash, _ = sha256_file(audit_path)
            self.assertEqual(audit_hashes[audit_document["audit_id"]], audit_hash)

    def test_generated_hashes_and_metadata_match_manifest(self) -> None:
        artifacts = {item["id"]: item for item in self.manifest["artifacts"]}
        for case in self.manifest["cases"]:
            if "generation" not in case:
                continue
            first = generate_pair(case["generation"]["parameters"])
            second = generate_pair(case["generation"]["parameters"])
            self.assertEqual(first.input.data, second.input.data)
            self.assertEqual(first.alpha.data, second.alpha.data)
            input_spec = artifacts[case["input"]]
            alpha_spec = artifacts[case["alpha"]]
            self.assertEqual(first.input.sha256, input_spec["sha256"])
            self.assertEqual(first.input.size_bytes, input_spec["size_bytes"])
            self.assertEqual(first.alpha.sha256, alpha_spec["sha256"])
            self.assertEqual(first.alpha.size_bytes, alpha_spec["size_bytes"])
            with Image.open(io.BytesIO(first.input.data)) as source:
                expected_size = (
                    (input_spec["height"], input_spec["width"])
                    if input_spec["exif_orientation"] >= 5
                    else (input_spec["width"], input_spec["height"])
                )
                self.assertEqual(expected_size, (alpha_spec["width"], alpha_spec["height"]))
                if source.mode == "RGBA":
                    oriented_source, orientation, encoded_size, encoded_mode = (
                        decode_oriented_image(first.input.data)
                    )
                    self.assertEqual(orientation, input_spec["exif_orientation"])
                    self.assertEqual(encoded_size, (input_spec["width"], input_spec["height"]))
                    self.assertEqual(encoded_mode, input_spec["mode"])
                    source_alpha = np.asarray(
                        oriented_source.getchannel("A"), dtype=np.uint8
                    )
                    with Image.open(io.BytesIO(first.alpha.data)) as alpha:
                        target_alpha = np.asarray(alpha, dtype=np.uint8)
                    self.assertTrue(np.all(target_alpha <= source_alpha))

    def test_repository_contains_no_corpus_media(self) -> None:
        self.assertEqual(audit_repository_media(REPOSITORY_ROOT), [])

    def test_repository_audit_allows_only_regular_json_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary)
            corpus = repository / "quality" / "golden" / "v1"
            corpus.mkdir(parents=True)
            (corpus / "manifest.json").write_text("{}", encoding="utf-8")
            (corpus / "README.md").write_text("metadata", encoding="utf-8")
            (corpus / "prediction.raw").write_bytes(b"raw-alpha")
            (corpus / "extensionless").write_bytes(b"payload")
            try:
                (corpus / "linked.json").symlink_to(corpus / "manifest.json")
            except OSError as error:
                self.skipTest(f"file symlinks unavailable: {error}")
            self.assertEqual(
                audit_repository_media(repository),
                [
                    "quality/golden/v1/extensionless",
                    "quality/golden/v1/linked.json",
                    "quality/golden/v1/prediction.raw",
                ],
            )

    def test_duplicate_casefolded_id_is_rejected(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        duplicate = copy.deepcopy(manifest["licenses"][0])
        duplicate["id"] = manifest["licenses"][0]["id"].upper()
        manifest["licenses"].append(duplicate)
        with self.assertRaisesRegex(CorpusError, "lowercase ASCII|duplicate"):
            validate_manifest(manifest)

    def test_unknown_manifest_field_is_rejected(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        manifest["typo_field"] = True
        with self.assertRaisesRegex(CorpusError, "unknown fields"):
            validate_manifest(manifest)

    def test_duplicate_json_keys_are_rejected_before_catalog_loading(self) -> None:
        raw = MANIFEST_PATH.read_text(encoding="utf-8").replace(
            '"schema_version": 1,',
            '"schema_version": 1,\n  "schema_version": 1,',
            1,
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "manifest.json"
            path.write_text(raw, encoding="utf-8")
            with self.assertRaisesRegex(CorpusError, "duplicate JSON object key"):
                load_manifest(path)

    def test_catalog_hash_mismatch_is_a_typed_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "manifest.json").write_bytes(MANIFEST_PATH.read_bytes())
            (directory / "metric-contract.json").write_bytes(
                METRIC_CONTRACT_PATH.read_bytes()
            )
            (directory / "exact-alpha-attestations.json").write_bytes(
                EXACT_ALPHA_REGISTRY_PATH.read_bytes()
            )
            (directory / "commons-catalog.json").write_bytes(
                COMMONS_CATALOG_PATH.read_bytes() + b" "
            )
            with self.assertRaisesRegex(CorpusError, "catalog hash mismatch"):
                load_manifest(directory / "manifest.json")

    def test_metric_contract_mutation_fails_manifest_loading(self) -> None:
        changed_contract = METRIC_CONTRACT_PATH.read_bytes().replace(
            b'"schema_version": 1', b'"schema_version": 2', 1
        )
        self.assertEqual(
            len(changed_contract), len(METRIC_CONTRACT_PATH.read_bytes())
        )
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "manifest.json").write_bytes(MANIFEST_PATH.read_bytes())
            (directory / "metric-contract.json").write_bytes(changed_contract)
            (directory / "commons-catalog.json").write_bytes(
                COMMONS_CATALOG_PATH.read_bytes()
            )
            with self.assertRaisesRegex(
                CorpusError, "invalid metric contract: metric contract hash mismatch"
            ):
                load_manifest(directory / "manifest.json")

    def test_unsafe_artifact_path_is_rejected(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        manifest["artifacts"][0]["cache_path"] = "generated/../escape.png"
        with self.assertRaisesRegex(CorpusError, "unsafe path"):
            validate_manifest(manifest)

    def test_aspect_and_source_alpha_coverage_are_derived_from_artifacts(self) -> None:
        wrong_aspect = copy.deepcopy(self.manifest)
        wrong_aspect["cases"][0]["aspect"] = "portrait"
        with self.assertRaisesRegex(CorpusError, "differs from oriented dimensions"):
            validate_manifest(wrong_aspect)

        false_rgb_claim = copy.deepcopy(self.manifest)
        rgb_case = next(
            case for case in false_rgb_claim["cases"] if case["source_mode"] == "RGB"
        )
        rgb_case["source_alpha_nonopaque"] = True
        with self.assertRaisesRegex(CorpusError, "conflicts with input alpha statistics"):
            validate_manifest(false_rgb_claim)

        missing_rgba_evidence = copy.deepcopy(self.manifest)
        rgba_input = next(
            artifact
            for artifact in missing_rgba_evidence["artifacts"]
            if artifact["role"] == "input" and artifact["mode"] == "RGBA"
        )
        del rgba_input["alpha_min"]
        with self.assertRaisesRegex(CorpusError, "alpha_min and alpha_max together"):
            validate_manifest(missing_rgba_evidence)

    def test_natural_provenance_identity_cannot_be_split_across_group_aliases(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        composited = [
            case for case in manifest["cases"] if case.get("composition") is not None
        ]
        composited[1]["composition"]["foreground"] = composited[0]["composition"][
            "foreground"
        ]
        with self.assertRaisesRegex(CorpusError, "split provenance identity"):
            validate_manifest(manifest)

    def test_published_alpha_cannot_be_relabelled_as_exact_without_attestation(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        composited = next(
            case for case in manifest["cases"] if case.get("composition") is not None
        )
        composited["evidence_tier"] = "exact-recomposited-alpha"
        with self.assertRaisesRegex(CorpusError, "ground-truth attestation"):
            validate_manifest(manifest)

    def test_pending_license_is_visible_in_development_and_fails_release(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        manifest["licenses"][0]["review_status"] = "pending"
        self.assertTrue(license_report(manifest, mode="development")["passed"])
        self.assertFalse(license_report(manifest, mode="release")["passed"])

    def test_license_review_requires_a_real_date_and_nonplaceholder_approver(self) -> None:
        invalid_date = copy.deepcopy(self.manifest)
        invalid_date["licenses"][0]["review_date"] = "2026-02-30"
        with self.assertRaisesRegex(CorpusError, "real YYYY-MM-DD"):
            validate_manifest(invalid_date)

        placeholder = copy.deepcopy(self.manifest)
        pending = next(
            license_record
            for license_record in placeholder["licenses"]
            if license_record["review_status"] == "pending"
        )
        pending["review_status"] = "approved"
        with self.assertRaisesRegex(CorpusError, "pending automated review"):
            validate_manifest(placeholder)

    def test_remote_source_download_policy_is_typed(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        remote = next(item for item in manifest["sources"] if item["kind"] == "https-file")
        remote["minimum_interval_seconds"] = -1
        with self.assertRaisesRegex(CorpusError, "minimum_interval_seconds"):
            validate_manifest(manifest)
        remote["minimum_interval_seconds"] = 1.0
        remote["requires_contact"] = "yes"
        with self.assertRaisesRegex(CorpusError, "requires_contact"):
            validate_manifest(manifest)

    def test_optional_upstream_sha1_is_typed(self) -> None:
        manifest = copy.deepcopy(self.manifest)
        remote = next(
            item for item in manifest["sources"] if "upstream_sha1" in item
        )
        remote["upstream_sha1"] = "not-a-sha1"
        with self.assertRaisesRegex(CorpusError, "upstream_sha1"):
            validate_manifest(manifest)

    def test_download_contact_is_explicitly_validated(self) -> None:
        self.assertEqual(
            _validate_contact("mailto:maintainer@bgdestroyer9000.org"),
            "mailto:maintainer@bgdestroyer9000.org",
        )
        self.assertEqual(
            _validate_contact("https://bgdestroyer9000.org/contact"),
            "https://bgdestroyer9000.org/contact",
        )
        self.assertIsNone(_validate_contact(None))
        for value in (
            "maintainer@example.com",
            "mailto:maintainer@example.com",
            "http://example.com",
            "https://user:pass@example.com",
            "https://bgdestroyer9000.org/contact?tracking=yes",
            "https://bgdestroyer9000.org/contact#maintainer",
        ):
            with self.subTest(value=value), self.assertRaises(CorpusError):
                _validate_contact(value)

    def test_download_redirects_are_limited_to_the_declared_https_origin(self) -> None:
        handler = _SameOriginHttpsRedirectHandler()
        request = urllib.request.Request("https://example.com/source.png")
        rejected = (
            "http://example.com/source.png",
            "https://other.example/source.png",
            "https://user:secret@example.com/source.png",
            "https://example.com:444/source.png",
            "https://example.com:invalid/source.png",
        )
        for redirect in rejected:
            with self.subTest(redirect=redirect), self.assertRaises(CorpusError):
                handler.redirect_request(
                    request,
                    None,
                    302,
                    "Found",
                    {},
                    redirect,
                )

        redirected = handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {},
            "https://example.com:443/immutable/source.png",
        )
        self.assertIsNotNone(redirected)
        self.assertEqual(
            redirected.full_url,
            "https://example.com:443/immutable/source.png",
        )


class CorpusMaterializationTests(unittest.TestCase):
    @classmethod
    def _generated_only_manifest(cls) -> dict[str, object]:
        manifest = copy.deepcopy(load_manifest(MANIFEST_PATH))
        manifest["cases"] = [item for item in manifest["cases"] if "generation" in item]
        artifact_ids = {
            artifact_id
            for case in manifest["cases"]
            for artifact_id in (case["input"], case["alpha"])
        }
        manifest["artifacts"] = [
            item for item in manifest["artifacts"] if item["id"] in artifact_ids
        ]
        source_ids = {item["source"] for item in manifest["artifacts"]}
        license_ids = {item["license"] for item in manifest["artifacts"]}
        manifest["sources"] = [item for item in manifest["sources"] if item["id"] in source_ids]
        manifest["licenses"] = [item for item in manifest["licenses"] if item["id"] in license_ids]
        validate_manifest(manifest)
        return manifest

    def test_cache_must_be_disjoint_from_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repo"
            repository.mkdir()
            with self.assertRaisesRegex(CorpusError, "outside"):
                require_external_cache(repository / "cache", repository)
            containing_cache = root
            with self.assertRaisesRegex(CorpusError, "contain"):
                require_external_cache(containing_cache, repository)

    def test_generated_subset_materializes_and_verifies_offline(self) -> None:
        manifest = self._generated_only_manifest()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repo"
            cache = root / "cache"
            repository.mkdir()
            summary = materialize(
                manifest, cache, repository, offline=True
            )
            self.assertEqual(summary.generated_cases, 20)
            self.assertEqual(summary.downloaded_sources, 0)
            self.assertEqual(summary.verified_artifacts, 40)
            self.assertEqual(verify_materialized(manifest, cache), 40)

    def test_materialized_rgba_alpha_statistics_are_verified(self) -> None:
        manifest = self._generated_only_manifest()
        rgba_input = next(
            artifact
            for artifact in manifest["artifacts"]
            if artifact["role"] == "input" and artifact["mode"] == "RGBA"
        )
        rgba_input["alpha_partial_percent"] += 0.000001
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repository"
            cache = root / "cache"
            repository.mkdir()
            with self.assertRaisesRegex(CorpusError, "RGBA alpha statistics mismatch"):
                materialize(manifest, cache, repository, offline=True)

    def test_materializer_rejects_symlinked_cache_components(self) -> None:
        manifest = self._generated_only_manifest()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repo"
            cache = root / "cache"
            outside = root / "outside"
            repository.mkdir()
            cache.mkdir()
            outside.mkdir()
            try:
                (cache / "generated").symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"directory symlinks unavailable: {error}")
            with self.assertRaisesRegex(CorpusError, "must not use symlinks"):
                materialize(manifest, cache, repository, offline=True)

    def test_missing_remote_artifact_fails_offline(self) -> None:
        manifest = load_manifest(MANIFEST_PATH)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repo"
            cache = root / "cache"
            repository.mkdir()
            with self.assertRaisesRegex(CorpusError, "offline corpus cache"):
                materialize(manifest, cache, repository, offline=True)


class ZipSafetyTests(unittest.TestCase):
    def _source(self, archive_bytes: bytes, member: str, member_bytes: bytes) -> dict[str, object]:
        return {
            "id": "fixture-archive",
            "kind": "https-zip",
            "url": "https://example.invalid/fixture.zip",
            "sha256": sha256_bytes(archive_bytes),
            "size_bytes": len(archive_bytes),
            "members": {
                member: {
                    "sha256": sha256_bytes(member_bytes),
                    "size_bytes": len(member_bytes),
                }
            },
        }

    def test_declared_zip_member_is_read_without_extracting_other_files(self) -> None:
        member = "safe/alpha.png"
        expected = b"alpha-bytes"
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "fixture.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(member, expected)
                archive.writestr("unused.txt", b"ignored")
            archive_bytes = archive_path.read_bytes()
            source = self._source(archive_bytes, member, expected)
            self.assertEqual(_zip_member_bytes(source, archive_path, member), expected)

    def test_zip_traversal_is_rejected_even_when_member_is_not_requested(self) -> None:
        member = "safe/alpha.png"
        expected = b"alpha-bytes"
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "fixture.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(member, expected)
                archive.writestr("../escape.txt", b"bad")
            source = self._source(archive_path.read_bytes(), member, expected)
            with self.assertRaisesRegex(CorpusError, "unsafe path"):
                _zip_member_bytes(source, archive_path, member)

    def test_zip_member_hash_mismatch_is_rejected(self) -> None:
        member = "safe/alpha.png"
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / "fixture.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(member, b"actual")
            source = self._source(archive_path.read_bytes(), member, b"expected")
            with self.assertRaisesRegex(CorpusError, "identity mismatch|size mismatch"):
                _zip_member_bytes(source, archive_path, member)


class LinearCompositeTests(unittest.TestCase):
    def _foreground(self, transparent_rgb: tuple[int, int, int]) -> tuple[bytes, np.ndarray]:
        rgba = np.zeros((5, 7, 4), dtype=np.uint8)
        rgba[:, :, :3] = np.array(transparent_rgb, dtype=np.uint8)
        rgba[1:4, 1:6, :3] = np.array([220, 70, 30], dtype=np.uint8)
        alpha = np.array(
            [
                [0, 0, 0, 0, 0],
                [0, 64, 128, 192, 255],
                [0, 128, 255, 128, 0],
            ],
            dtype=np.uint8,
        )
        rgba[1:4, 1:6, 3] = alpha
        return canonical_png(rgba, "RGBA"), rgba[:, :, 3]

    def _parameters(self) -> dict[str, object]:
        return {
            "max_foreground_side": 128,
            "aspect": "landscape",
            "canvas_scale_percent": 100,
            "align_x": 0.0,
            "align_y": 0.0,
            "background": "studio-cool",
            "seed": 17,
        }

    def test_composite_is_deterministic_and_preserves_source_alpha(self) -> None:
        foreground, source_alpha = self._foreground((10, 20, 30))
        first = compose_foreground(foreground, self._parameters())
        second = compose_foreground(foreground, self._parameters())
        self.assertEqual(first.input.data, second.input.data)
        self.assertEqual(first.alpha.data, second.alpha.data)
        with Image.open(io.BytesIO(first.alpha.data)) as alpha:
            materialized = np.asarray(alpha, dtype=np.uint8)
        self.assertEqual(materialized.shape, (6, 8))
        np.testing.assert_array_equal(materialized[:5, :7], source_alpha)
        self.assertEqual(int(np.max(materialized[5:, :])), 0)
        self.assertEqual(int(np.max(materialized[:, 7:])), 0)

    def test_fully_transparent_rgb_junk_cannot_change_composite(self) -> None:
        first, _ = self._foreground((0, 0, 0))
        second, _ = self._foreground((255, 19, 240))
        first_pair = compose_foreground(first, self._parameters())
        second_pair = compose_foreground(second, self._parameters())
        self.assertEqual(first_pair.input.data, second_pair.input.data)
        self.assertEqual(first_pair.alpha.data, second_pair.alpha.data)

    def test_compositor_rejects_non_rgba_foreground(self) -> None:
        rgb = canonical_png(np.zeros((5, 7, 3), dtype=np.uint8), "RGB")
        with self.assertRaisesRegex(GenerationError, "straight RGBA"):
            compose_foreground(rgb, self._parameters())


if __name__ == "__main__":
    unittest.main()
