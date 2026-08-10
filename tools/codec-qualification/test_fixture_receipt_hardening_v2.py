from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import codec_v2 as common  # noqa: E402
import test_validate_run_v2 as support  # noqa: E402
import validate_fixture_manifest_v2 as fixtures  # noqa: E402
import validate_independent_decode_receipt_v2 as receipts  # noqa: E402


def _artifact(bundle: support.Bundle, artifact_id: str) -> dict:
    return next(
        artifact
        for artifact in bundle.fixture_manifest["artifacts"]
        if artifact["artifact_id"] == artifact_id
    )


def _replace_artifact_bytes(
    bundle: support.Bundle, artifact: dict, data: bytes
) -> None:
    (bundle.fixture_root / artifact["path"]).write_bytes(data)
    artifact["sha256"] = hashlib.sha256(data).hexdigest()
    artifact["size_bytes"] = len(data)


def _replace_encode_planes(
    bundle: support.Bundle,
    *,
    source_rgba: bytes,
    expected_rgba: bytes,
) -> None:
    case = bundle.fixture_manifest["cases"][0]
    source_artifact = _artifact(bundle, "source-rgba")
    expected_rgba_artifact = _artifact(bundle, "expected-rgba")
    expected_alpha_artifact = _artifact(bundle, "expected-alpha")
    receipt_artifact = _artifact(bundle, "expected-receipt")

    _replace_artifact_bytes(bundle, source_artifact, source_rgba)
    _replace_artifact_bytes(bundle, expected_rgba_artifact, expected_rgba)
    _replace_artifact_bytes(
        bundle, expected_alpha_artifact, expected_rgba[3::4]
    )

    source_facts = support._pixel_facts(
        source_rgba, contract="source-straight-rgba8-v1"
    )
    expected_facts = support._pixel_facts(
        expected_rgba, contract="oriented-straight-rgba8-v1"
    )
    case["input_pixel_facts"] = source_facts
    case["expected"]["pixel_facts"] = expected_facts

    receipt = support._receipt(
        generator=bundle.reference_generator,
        input_artifact=bundle.expected_container,
        input_role="expected-container",
        rgba_artifact_id="expected-rgba",
        rgba=expected_rgba,
        alpha_artifact_id="expected-alpha",
        facts=expected_facts,
    )
    _replace_artifact_bytes(
        bundle, receipt_artifact, common.canonical_bytes(receipt)
    )


def _replace_with_accepted_decode_case(
    bundle: support.Bundle, *, expected_rgba: bytes | None = None
) -> None:
    if expected_rgba is None:
        expected_rgba = bundle.source_rgba
    expected_facts = support._pixel_facts(
        expected_rgba, contract="oriented-straight-rgba8-v1"
    )
    _replace_artifact_bytes(
        bundle, _artifact(bundle, "expected-rgba"), expected_rgba
    )
    _replace_artifact_bytes(
        bundle, _artifact(bundle, "expected-alpha"), expected_rgba[3::4]
    )
    input_container = {
        "artifact_id": "decode-input-container",
        "role": "input-container",
        **support._write(
            bundle.fixture_root,
            "media/decode-input.avif",
            b"synthetic decode input avif container\n",
        ),
        "media_type": "image/avif",
        "generator_id": "container-generator",
        "license_id": "synthetic-license",
    }
    receipt = support._receipt(
        generator=bundle.reference_generator,
        input_artifact=input_container,
        input_role="input-container",
        rgba_artifact_id="expected-rgba",
        rgba=expected_rgba,
        alpha_artifact_id="expected-alpha",
        facts=expected_facts,
    )
    receipt_artifact = {
        "artifact_id": "decode-input-receipt",
        "role": "independent-decode-receipt",
        **support._write(
            bundle.fixture_root,
            "receipts/decode-input.json",
            common.canonical_bytes(receipt),
        ),
        "media_type": "application/vnd.bgd.independent-decode-receipt+json",
        "generator_id": "independent-decoder",
        "license_id": "synthetic-license",
    }
    request = {
        "contract_id": fixtures.REQUEST_CONTRACT,
        "entrypoint": "candidate-decode",
        "input_artifact_id": "decode-input-container",
        "decode": {"apply_container_transforms": True},
        "encode": None,
    }
    case = {
        "case_id": "accepted-decode",
        "gate": "avif-decode",
        "disposition": "accepted",
        "semantic_classes": ["irot-and-imir"],
        "input_artifact_id": "decode-input-container",
        "execution_request": request,
        "execution_request_sha256": fixtures.request_sha256(request),
        "input_pixel_facts": None,
        "expected": {
            "outcome": "decoded-rgba8",
            "reference_generator_id": "independent-decoder",
            "container_artifact_id": None,
            "rgba_artifact_id": "expected-rgba",
            "alpha_artifact_id": "expected-alpha",
            "independent_decode_receipt_artifact_id": "decode-input-receipt",
            "pixel_facts": expected_facts,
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
    bundle.fixture_manifest["artifacts"].extend(
        [input_container, receipt_artifact]
    )
    bundle.fixture_manifest["artifacts"].sort(
        key=lambda artifact: artifact["artifact_id"]
    )
    bundle.fixture_manifest["cases"] = [case]
    bundle.fixture_manifest["coverage"] = {
        "avif-decode": {
            "case_ids": ["accepted-decode"],
            "accepted": ["irot-and-imir"],
            "rejected": [],
            "complete": False,
        },
        "avif-encode": {
            "case_ids": [],
            "accepted": [],
            "rejected": [],
            "complete": False,
        },
        "heif-decode": {
            "case_ids": [],
            "accepted": [],
            "rejected": [],
            "complete": False,
        },
    }


class FixtureReceiptHardeningV2Tests(unittest.TestCase):
    def _validate_fixture(self, bundle: support.Bundle) -> None:
        fixtures.decode_manifest(
            common.canonical_bytes(bundle.fixture_manifest),
            artifact_root=bundle.fixture_root,
        )

    def test_receipt_duration_cannot_exceed_invocation_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            receipt_artifact = _artifact(bundle, "expected-receipt")
            receipt = json.loads(
                (bundle.fixture_root / receipt_artifact["path"]).read_text()
            )
            receipt["invocation"]["timeout_milliseconds"] = 500
            invocation_payload = dict(receipt["invocation"])
            invocation_payload.pop("invocation_sha256")
            receipt["invocation"]["invocation_sha256"] = common.canonical_digest(
                receipts.INVOCATION_CONTRACT, invocation_payload
            )
            receipt["receipt_sha256"] = receipts.receipt_sha256(receipt)

            with self.assertRaisesRegex(
                common.CodecV2Error, "duration exceeds its invocation timeout"
            ):
                receipts.decode_receipt(common.canonical_bytes(receipt))

    def test_hidden_rgb_semantic_requires_nonvacuous_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            rgba = bytearray(bundle.source_rgba)
            rgba[0:3] = b"\0\0\0"
            _replace_encode_planes(
                bundle, source_rgba=bytes(rgba), expected_rgba=bytes(rgba)
            )

            with self.assertRaisesRegex(
                common.CodecV2Error,
                "must exercise nonzero RGB beneath transparent source pixels",
            ):
                self._validate_fixture(bundle)

    def test_hidden_rgb_semantic_requires_exact_observed_hidden_rgb(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            source = bytearray(bundle.source_rgba)
            source[0] += 1
            _replace_encode_planes(
                bundle,
                source_rgba=bytes(source),
                expected_rgba=bundle.source_rgba,
            )

            with self.assertRaisesRegex(
                common.CodecV2Error, "must preserve exact hidden RGB"
            ):
                self._validate_fixture(bundle)

    def test_soft_alpha_semantic_requires_partial_alpha(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            rgba = bytearray(bundle.source_rgba)
            rgba[7] = 255
            rgba[11] = 255
            _replace_encode_planes(
                bundle, source_rgba=bytes(rgba), expected_rgba=bytes(rgba)
            )

            with self.assertRaisesRegex(
                common.CodecV2Error, "must exercise partial alpha"
            ):
                self._validate_fixture(bundle)

    def test_quality_100_lossy_semantic_requires_quality_100_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            case = bundle.fixture_manifest["cases"][0]
            case["semantic_classes"].append("quality-100-lossy")
            case["semantic_classes"].sort()
            case["execution_request"]["encode"]["color_quality"] = 99
            case["execution_request_sha256"] = fixtures.request_sha256(
                case["execution_request"]
            )
            accepted = bundle.fixture_manifest["coverage"]["avif-encode"][
                "accepted"
            ]
            accepted.append("quality-100-lossy")
            accepted.sort()

            with self.assertRaisesRegex(
                common.CodecV2Error, "must exercise color quality 100"
            ):
                self._validate_fixture(bundle)

    def test_quality_100_lossy_semantic_requires_observed_rgb_loss(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            case = bundle.fixture_manifest["cases"][0]
            case["semantic_classes"].append("quality-100-lossy")
            case["semantic_classes"].sort()
            accepted = bundle.fixture_manifest["coverage"]["avif-encode"][
                "accepted"
            ]
            accepted.append("quality-100-lossy")
            accepted.sort()

            with self.assertRaisesRegex(
                common.CodecV2Error, "must observe nonzero RGB loss"
            ):
                self._validate_fixture(bundle)

    def test_rejection_full_decode_safety_matches_v1(self) -> None:
        base = {
            "error_code": "typed-rejection",
            "stage": "decode",
            "full_decode_started": True,
            "partial_output_created": False,
        }
        with self.assertRaisesRegex(
            common.CodecV2Error, "must reject before full decode"
        ):
            fixtures._validate_rejection(
                base,
                "resource rejection",
                "avif-decode",
                ["declared-resource-limit"],
            )

        encode = copy.deepcopy(base)
        encode["stage"] = "encode"
        with self.assertRaisesRegex(
            common.CodecV2Error, "encoder rejection cannot claim a full decode"
        ):
            fixtures._validate_rejection(
                encode,
                "encode rejection",
                "avif-encode",
                ["worker-limit"],
            )

        self.assertEqual(
            fixtures._validate_rejection(
                base,
                "malformed rejection",
                "avif-decode",
                ["truncated-or-malformed"],
            ),
            base,
        )

        probe = copy.deepcopy(base)
        probe["stage"] = "container-probe"
        with self.assertRaisesRegex(
            common.CodecV2Error,
            "container-probe rejection cannot claim a full decode",
        ):
            fixtures._validate_rejection(
                probe,
                "malformed probe rejection",
                "avif-decode",
                ["truncated-or-malformed"],
            )

    def test_encode_reference_decoder_must_differ_from_container_generator(self) -> None:
        fields = (
            "implementation_family",
            "immutable_revision",
            "source_archive",
            "executable",
            "recipe",
        )
        for field in fields:
            with self.subTest(field=field):
                with tempfile.TemporaryDirectory() as directory:
                    bundle = support.Bundle(Path(directory))
                    container_generator = next(
                        generator
                        for generator in bundle.fixture_manifest["generators"]
                        if generator["generator_id"] == "container-generator"
                    )
                    container_generator[field] = copy.deepcopy(
                        bundle.reference_generator[field]
                    )

                    with self.assertRaisesRegex(
                        common.CodecV2Error,
                        "not structurally disjoint from the expected-container generator",
                    ):
                        self._validate_fixture(bundle)

    def test_decode_reference_rejects_relabelled_shared_generator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            _replace_with_accepted_decode_case(bundle)
            container_generator = next(
                generator
                for generator in bundle.fixture_manifest["generators"]
                if generator["generator_id"] == "container-generator"
            )
            container_generator["implementation_family"] = "relabeled-container"
            for field in (
                "immutable_revision",
                "source_archive",
                "executable",
                "recipe",
            ):
                container_generator[field] = copy.deepcopy(
                    bundle.reference_generator[field]
                )

            with self.assertRaisesRegex(
                common.CodecV2Error,
                "not structurally disjoint from the accepted input-container generator",
            ):
                self._validate_fixture(bundle)

    def test_decode_hidden_rgb_semantic_requires_nonvacuous_expected_pixels(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = support.Bundle(Path(directory))
            rgba = bytearray(bundle.source_rgba)
            rgba[0:3] = b"\0\0\0"
            _replace_with_accepted_decode_case(
                bundle, expected_rgba=bytes(rgba)
            )
            case = bundle.fixture_manifest["cases"][0]
            case["semantic_classes"] = ["hidden-rgb-alpha-zero"]
            coverage = bundle.fixture_manifest["coverage"]["avif-decode"]
            coverage["accepted"] = ["hidden-rgb-alpha-zero"]

            with self.assertRaisesRegex(
                common.CodecV2Error,
                "must exercise nonzero RGB beneath transparent expected pixels",
            ):
                self._validate_fixture(bundle)


if __name__ == "__main__":
    unittest.main()
