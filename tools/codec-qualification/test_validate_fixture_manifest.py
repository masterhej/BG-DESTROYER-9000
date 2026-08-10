from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import validate_fixture_manifest as fixtures  # noqa: E402


def _binding(root: Path, relative: str, data: bytes) -> dict[str, object]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {
        "path": relative,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


def _generator(
    root: Path,
    generator_id: str,
    role: str,
    family: str,
    independent: bool,
) -> dict[str, object]:
    return {
        "generator_id": generator_id,
        "role": role,
        "name": f"{generator_id} tool",
        "version": "1.2.3",
        "implementation_family": family,
        "independent_of_candidate": independent,
        "source_url": f"https://fixtures.invalid/{generator_id}",
        "immutable_revision": "1" * 40,
        "source_archive": {
            "url": f"https://fixtures.invalid/{generator_id}/archive/1111111111111111111111111111111111111111.tar.gz",
            "sha256": "2" * 64,
            "size_bytes": 12345,
        },
        "executable": _binding(root, f"tools/{generator_id}", generator_id.encode()),
        "recipe": _binding(root, f"recipes/{generator_id}.json", b'{"recipe":1}\n'),
        "license_id": "fixture-license",
    }


def _artifact(
    binding: dict[str, object],
    artifact_id: str,
    role: str,
    media_type: str,
    generator_id: str,
) -> dict[str, object]:
    return {
        "artifact_id": artifact_id,
        "role": role,
        **binding,
        "media_type": media_type,
        "generator_id": generator_id,
        "license_id": "fixture-license",
    }


def _pixel_facts(
    rgba: bytes,
    *,
    width: int,
    height: int,
    pixel_contract: str,
) -> dict[str, object]:
    if len(rgba) != width * height * 4:
        raise AssertionError("test RGBA length must match dimensions")
    alpha = rgba[3::4]
    transparent = sum(value == 0 for value in alpha)
    partial = sum(0 < value < 255 for value in alpha)
    opaque = sum(value == 255 for value in alpha)
    hidden_rgb = b"".join(
        rgba[index : index + 3]
        for index in range(0, len(rgba), 4)
        if rgba[index + 3] == 0
    )
    return {
        "pixel_contract": pixel_contract,
        "width": width,
        "height": height,
        "rgba_sha256": hashlib.sha256(rgba).hexdigest(),
        "alpha_sha256": hashlib.sha256(alpha).hexdigest(),
        "alpha_min": min(alpha),
        "alpha_max": max(alpha),
        "alpha_level_count": len(set(alpha)),
        "transparent_pixel_count": transparent,
        "partial_alpha_pixel_count": partial,
        "opaque_pixel_count": opaque,
        "hidden_rgb_nonzero_transparent_pixel_count": sum(
            any(rgba[index : index + 3])
            for index in range(0, len(rgba), 4)
            if rgba[index + 3] == 0
        ),
        "hidden_rgb_sha256": (
            hashlib.sha256(hidden_rgb).hexdigest() if transparent else None
        ),
        "orientation_contract": "identity",
        "color_contract": "srgb8-v1",
        "alpha_contract": "straight-unassociated-dirty-v1",
    }


def _manifest(root: Path) -> dict[str, object]:
    manifest = json.loads((ROOT / "codecs/fixtures/v1/manifest.json").read_text())
    license_evidence = _binding(root, "licenses/fixture-license.txt", b"CC0 fixture evidence\n")
    manifest["licenses"] = [
        {
            "license_id": "fixture-license",
            "spdx": "CC0-1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt",
            "source_page": "https://creativecommons.org/publicdomain/zero/1.0/",
            "evidence": license_evidence,
            "distribution": "redistributable",
            "review_status": "approved",
            "reviewer_name": "Alice Reviewer",
            "review_date": "2026-08-09",
        }
    ]
    manifest["generators"] = [
        _generator(
            root,
            "container-generator",
            "input-container-generator",
            "fixture-builder",
            False,
        ),
        _generator(
            root,
            "reference-generator",
            "independent-reference",
            "independent-decoder",
            True,
        ),
    ]
    rgba = bytes([5, 6, 7, 0, 100, 110, 120, 255])
    alpha = bytes([0, 255])
    manifest["artifacts"] = [
        _artifact(
            _binding(root, "media/input.avif", b"qualification-only avif fixture"),
            "input-avif",
            "input-container",
            "image/avif",
            "container-generator",
        ),
        _artifact(
            _binding(root, "expected/reference.rgba", rgba),
            "expected-rgba",
            "expected-rgba",
            "application/x-bgd-rgba8",
            "reference-generator",
        ),
        _artifact(
            _binding(root, "expected/reference.alpha", alpha),
            "expected-alpha",
            "expected-alpha",
            "application/x-bgd-alpha8",
            "reference-generator",
        ),
    ]
    manifest["cases"] = [
        {
            "case_id": "hidden-rgb",
            "gate": "avif-decode",
            "disposition": "accepted",
            "semantic_classes": ["hidden-rgb-alpha-zero"],
            "input_artifact_id": "input-avif",
            "input_pixel_facts": None,
            "expected": {
                "outcome": "decoded-rgba8",
                "reference_generator_id": "reference-generator",
                "container_artifact_id": None,
                "rgba_artifact_id": "expected-rgba",
                "alpha_artifact_id": "expected-alpha",
                "pixel_facts": {
                    "pixel_contract": "oriented-straight-rgba8-v1",
                    "width": 2,
                    "height": 1,
                    "rgba_sha256": hashlib.sha256(rgba).hexdigest(),
                    "alpha_sha256": hashlib.sha256(alpha).hexdigest(),
                    "alpha_min": 0,
                    "alpha_max": 255,
                    "alpha_level_count": 2,
                    "transparent_pixel_count": 1,
                    "partial_alpha_pixel_count": 0,
                    "opaque_pixel_count": 1,
                    "hidden_rgb_nonzero_transparent_pixel_count": 1,
                    "hidden_rgb_sha256": hashlib.sha256(bytes([5, 6, 7])).hexdigest(),
                    "orientation_contract": "identity",
                    "color_contract": "srgb8-v1",
                    "alpha_contract": "straight-unassociated-dirty-v1",
                },
                "comparison": {
                    "mode": "exact-rgba8",
                    "dimensions": "exact",
                    "alpha": "exact",
                    "max_rgb_channel_delta": 0,
                    "max_rgb_absolute_error_sum": 0,
                },
                "rejection": None,
            },
        }
    ]
    return manifest


def _encode_manifest(root: Path) -> dict[str, object]:
    manifest = _manifest(root)
    manifest["generators"].append(
        _generator(
            root,
            "raster-generator",
            "input-raster-generator",
            "fixture-raster",
            False,
        )
    )
    source_rgba = bytes([5, 6, 7, 0, 100, 110, 120, 255])
    reference_rgba = source_rgba
    reference_alpha = reference_rgba[3::4]
    manifest["artifacts"] = [
        _artifact(
            _binding(root, "media/source.rgba", source_rgba),
            "source-rgba",
            "input-rgba",
            "application/x-bgd-rgba8",
            "raster-generator",
        ),
        _artifact(
            _binding(root, "expected/reference.avif", b"independent reference avif"),
            "reference-avif",
            "expected-container",
            "image/avif",
            "container-generator",
        ),
        _artifact(
            _binding(root, "expected/encode-reference.rgba", reference_rgba),
            "encode-reference-rgba",
            "expected-rgba",
            "application/x-bgd-rgba8",
            "reference-generator",
        ),
        _artifact(
            _binding(root, "expected/encode-reference.alpha", reference_alpha),
            "encode-reference-alpha",
            "expected-alpha",
            "application/x-bgd-alpha8",
            "reference-generator",
        ),
    ]
    manifest["cases"] = [
        {
            "case_id": "encode-hidden-rgb",
            "gate": "avif-encode",
            "disposition": "accepted",
            "semantic_classes": ["hidden-rgb-alpha-zero"],
            "input_artifact_id": "source-rgba",
            "input_pixel_facts": _pixel_facts(
                source_rgba,
                width=2,
                height=1,
                pixel_contract="source-straight-rgba8-v1",
            ),
            "expected": {
                "outcome": "encoded-container-and-independent-rgba8",
                "reference_generator_id": "reference-generator",
                "container_artifact_id": "reference-avif",
                "rgba_artifact_id": "encode-reference-rgba",
                "alpha_artifact_id": "encode-reference-alpha",
                "pixel_facts": _pixel_facts(
                    reference_rgba,
                    width=2,
                    height=1,
                    pixel_contract="oriented-straight-rgba8-v1",
                ),
                "comparison": {
                    "mode": "exact-rgba8",
                    "dimensions": "exact",
                    "alpha": "exact",
                    "max_rgb_channel_delta": 0,
                    "max_rgb_absolute_error_sum": 0,
                },
                "rejection": None,
            },
        }
    ]
    return manifest


class FixtureManifestTests(unittest.TestCase):
    def test_checked_in_empty_manifest_and_schema_validate(self) -> None:
        manifest = fixtures.load_manifest(ROOT / "codecs/fixtures/v1/manifest.json")
        self.assertEqual(manifest["cases"], [])
        self.assertEqual(manifest["fixture_status"]["avif_decode"], "incomplete")
        self.assertNotIn("passed", manifest["fixture_status"].values())
        self.assertNotIn("failed", manifest["fixture_status"].values())
        self.assertEqual(
            manifest["candidate_execution_contract"]["implementation_status"],
            "contracts-implemented-runner-pending",
        )
        self.assertFalse(
            manifest["candidate_execution_contract"][
                "fixture_manifest_is_execution_evidence"
            ]
        )
        self.assertEqual(
            tuple(
                manifest["candidate_execution_contract"][
                    "pending_payload_bridges"
                ]
            ),
            fixtures.PENDING_PAYLOAD_BRIDGES,
        )
        schema = json.loads((ROOT / "codecs/fixtures/v1/manifest.schema.json").read_text())
        self.assertEqual(schema["properties"]["qualification_only"], {"const": True})

    def test_external_accepted_case_cross_links_raw_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _manifest(root)
            loaded = fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)
            self.assertEqual(len(loaded["cases"]), 1)

    def test_fixture_contract_cannot_claim_candidate_execution_or_promotion(self) -> None:
        manifest = json.loads((ROOT / "codecs/fixtures/v1/manifest.json").read_text())
        manifest["candidate_execution_contract"]["implementation_status"] = "complete"
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "execution runner"):
            fixtures.decode_manifest(json.dumps(manifest).encode())

        manifest = json.loads((ROOT / "codecs/fixtures/v1/manifest.json").read_text())
        manifest["candidate_execution_contract"]["fixture_definition_can_promote"] = True
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "promotion-eligible"):
            fixtures.decode_manifest(json.dumps(manifest).encode())

        manifest = json.loads((ROOT / "codecs/fixtures/v1/manifest.json").read_text())
        manifest["candidate_execution_contract"]["required_result_bindings"].pop()
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "immutable v1 contract"):
            fixtures.decode_manifest(json.dumps(manifest).encode())

        manifest = json.loads((ROOT / "codecs/fixtures/v1/manifest.json").read_text())
        manifest["candidate_execution_contract"]["pending_payload_bridges"] = []
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "v1 blocker set"):
            fixtures.decode_manifest(json.dumps(manifest).encode())

    def test_empty_or_incomplete_coverage_cannot_be_definition_complete(self) -> None:
        runtime_status = json.loads(
            (ROOT / "codecs/fixtures/v1/manifest.json").read_text()
        )
        runtime_status["fixture_status"]["avif_decode"] = "passed"
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "unsupported status"):
            fixtures.decode_manifest(json.dumps(runtime_status).encode())

        empty = json.loads((ROOT / "codecs/fixtures/v1/manifest.json").read_text())
        empty["fixture_status"]["avif_decode"] = "definition-complete"
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "empty fixture manifest"):
            fixtures.decode_manifest(json.dumps(empty).encode())

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _manifest(root)
            manifest["fixture_status"]["avif_decode"] = "definition-complete"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "full accepted coverage"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

    def test_independent_reference_and_named_license_are_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _manifest(root)
            manifest["generators"][1]["implementation_family"] = "libavif"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "candidate codec family"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

            manifest = _manifest(root)
            manifest["licenses"][0]["reviewer_name"] = "Maintainers"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "name an individual"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

    def test_exact_and_bounded_rgb_modes_keep_alpha_and_dimensions_exact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _manifest(root)
            comparison = manifest["cases"][0]["expected"]["comparison"]
            comparison["mode"] = "bounded-rgb8-exact-alpha"
            comparison["max_rgb_channel_delta"] = 1
            comparison["max_rgb_absolute_error_sum"] = 6
            fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

            comparison["alpha"] = "tolerant"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "exact dimensions and alpha"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

    def test_encode_source_facts_are_required_and_verified_independently(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _encode_manifest(root)
            fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

            missing_facts = _encode_manifest(root)
            missing_facts["cases"][0]["input_pixel_facts"] = None
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "must be an object"):
                fixtures.decode_manifest(
                    json.dumps(missing_facts).encode(), artifact_root=root
                )

            wrong_alpha = _encode_manifest(root)
            wrong_alpha["cases"][0]["input_pixel_facts"]["alpha_sha256"] = "f" * 64
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "source-input alpha hash"):
                fixtures.decode_manifest(
                    json.dumps(wrong_alpha).encode(), artifact_root=root
                )

            wrong_hidden_rgb = _encode_manifest(root)
            wrong_hidden_rgb["cases"][0]["input_pixel_facts"][
                "hidden_rgb_nonzero_transparent_pixel_count"
            ] = 0
            with self.assertRaisesRegex(
                fixtures.FixtureManifestError, "source-input .* does not match raw facts"
            ):
                fixtures.decode_manifest(
                    json.dumps(wrong_hidden_rgb).encode(), artifact_root=root
                )

    def test_encode_reference_must_satisfy_source_bound_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _encode_manifest(root)
            changed_reference = bytes([15, 6, 7, 0, 100, 110, 120, 255])
            binding = _binding(
                root, "expected/encode-reference.rgba", changed_reference
            )
            reference_artifact = next(
                artifact
                for artifact in manifest["artifacts"]
                if artifact["artifact_id"] == "encode-reference-rgba"
            )
            reference_artifact.update(binding)
            manifest["cases"][0]["expected"]["pixel_facts"] = _pixel_facts(
                changed_reference,
                width=2,
                height=1,
                pixel_contract="oriented-straight-rgba8-v1",
            )
            with self.assertRaisesRegex(
                fixtures.FixtureManifestError, "exceeds its declared RGB bounds"
            ):
                fixtures.decode_manifest(
                    json.dumps(manifest).encode(), artifact_root=root
                )

    def test_artifact_hash_traversal_and_symlink_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _manifest(root)
            manifest["artifacts"][0]["path"] = "../input.avif"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "unsafe path component"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

            manifest = _manifest(root)
            target = root / "actual.avif"
            target.write_bytes(b"qualification-only avif fixture")
            link = root / "media/input-link.avif"
            link.symlink_to(target)
            manifest["artifacts"][0]["path"] = "media/input-link.avif"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "must not use symlinks"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

            manifest = _manifest(root)
            (root / "media/input.avif").write_bytes(b"changed")
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "size mismatch|hash mismatch"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

    def test_outcome_artifact_roles_and_raw_facts_are_cross_checked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = _manifest(root)
            manifest["cases"][0]["expected"]["rgba_artifact_id"] = "expected-alpha"
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "expected-rgba"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

            manifest = _manifest(root)
            manifest["cases"][0]["expected"]["pixel_facts"]["opaque_pixel_count"] = 0
            manifest["cases"][0]["expected"]["pixel_facts"]["partial_alpha_pixel_count"] = 1
            with self.assertRaisesRegex(fixtures.FixtureManifestError, "declared .* does not match raw facts"):
                fixtures.decode_manifest(json.dumps(manifest).encode(), artifact_root=root)

    def test_duplicate_json_keys_and_repository_media_root_are_rejected(self) -> None:
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "duplicate JSON key"):
            fixtures.decode_manifest(b'{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(fixtures.FixtureManifestError, "disjoint"):
            fixtures.decode_manifest(
                (ROOT / "codecs/fixtures/v1/manifest.json").read_bytes(),
                artifact_root=ROOT,
            )


if __name__ == "__main__":
    unittest.main()
