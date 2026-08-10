from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import jsonschema
except ModuleNotFoundError:
    jsonschema = None


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import codec_v2 as common  # noqa: E402
import validate_source_build as source_build  # noqa: E402
import validate_source_build_bridge as bridge  # noqa: E402


def _payload() -> source_build.ValidatedSourceBuildPayloadV1:
    return source_build.ValidatedSourceBuildPayloadV1(
        registry_id="bgd-codec-candidates-v1",
        registry_sha256="1" * 64,
        registry_size_bytes=101,
        candidate_id=source_build.CANDIDATE_ID,
        candidate_record_sha256="2" * 64,
        target=source_build.TARGET,
        report_id=source_build.REPORT_ID,
        report_schema_version=4,
        report_sha256="3" * 64,
        report_size_bytes=303,
        inventory_id=source_build.INVENTORY_ID,
        inventory_schema_version=3,
        inventory_sha256="4" * 64,
        inventory_size_bytes=404,
        clean_runs=2,
        commands=34,
        artifacts=10,
        source_snapshots=3,
        runtime_probe_sha256="5" * 64,
        runtime_probe_size_bytes=505,
        runtime_probe_roundtrip_contract=source_build.RUNTIME_PROBE_ROUNDTRIP_CONTRACT,
        validated_negative_claims=source_build.VALIDATED_NEGATIVE_CLAIMS,
    )


def _rehash(value: dict) -> None:
    value["validated_facts_sha256"] = common.canonical_digest(
        bridge.FACTS_CONTRACT, value["validated_facts"]
    )
    value["descriptor_sha256"] = bridge.descriptor_sha256(value)


class SourceBuildBridgeTests(unittest.TestCase):
    def test_valid_descriptor_revalidates_raw_payload_every_time(self) -> None:
        payload = _payload()
        descriptor = bridge.descriptor_from_payload(payload)
        data = common.canonical_bytes(descriptor)
        with mock.patch.object(
            source_build, "validate_source_build_payload_v1", return_value=payload
        ) as raw:
            first = bridge.validate_bridge(data, bundle_root=Path("/tmp/bridge-root-a"))
            second = bridge.validate_bridge(data, bundle_root=Path("/tmp/bridge-root-b"))
        self.assertEqual(raw.call_count, 2)
        self.assertEqual(first, second)
        self.assertEqual(first.report_sha256, payload.report_sha256)
        self.assertFalse(any("path" in field for field in first.__dataclass_fields__))
        self.assertEqual(
            raw.call_args_list[0].args[0],
            Path("/tmp/bridge-root-a/evidence")
            / f"source-build-report.{payload.report_sha256}.json",
        )

    def test_forged_descriptor_is_not_usable_when_raw_revalidation_fails(self) -> None:
        descriptor = bridge.descriptor_from_payload(_payload())
        with mock.patch.object(
            source_build,
            "validate_source_build_payload_v1",
            side_effect=source_build.SourceBuildValidationError("raw bundle changed"),
        ), self.assertRaisesRegex(common.CodecV2Error, "raw bundle changed"):
            bridge.validate_bridge(
                common.canonical_bytes(descriptor), bundle_root=Path("/tmp/bridge-root")
            )

    def test_every_caller_controlled_identity_is_compared_to_raw_facts(self) -> None:
        payload = _payload()
        mutations = (
            ("registry", "sha256", "6" * 64),
            ("candidate", "candidate_record_sha256", "7" * 64),
            ("report", "size_bytes", 304),
            ("inventory", "sha256", "8" * 64),
            ("runtime_probe", "sha256", "9" * 64),
        )
        for section, field, replacement in mutations:
            with self.subTest(section=section, field=field):
                descriptor = bridge.descriptor_from_payload(payload)
                descriptor["validated_facts"][section][field] = replacement
                _rehash(descriptor)
                with mock.patch.object(
                    source_build,
                    "validate_source_build_payload_v1",
                    return_value=payload,
                ), self.assertRaisesRegex(
                    common.CodecV2Error, "differs from freshly validated raw facts"
                ):
                    bridge.validate_bridge(
                        common.canonical_bytes(descriptor),
                        bundle_root=Path("/tmp/bridge-root"),
                    )

    def test_target_and_promotion_claims_fail_closed(self) -> None:
        mutations = (
            ("promotion_evidence_eligible", True, "satisfy no registry bridge"),
            ("candidate_promotion_claim", True, "satisfy no registry bridge"),
            ("registry_gate_effect", "passed", "satisfy no registry bridge"),
            ("satisfies_registry_payload_bridges", ["target-package"], "satisfy no registry bridge"),
        )
        for field, replacement, message in mutations:
            with self.subTest(field=field):
                descriptor = bridge.descriptor_from_payload(_payload())
                descriptor[field] = replacement
                descriptor["descriptor_sha256"] = bridge.descriptor_sha256(descriptor)
                with self.assertRaisesRegex(common.CodecV2Error, message):
                    bridge.decode_descriptor(common.canonical_bytes(descriptor))

        descriptor = bridge.descriptor_from_payload(_payload())
        descriptor["validated_facts"]["target"] = "x86_64-pc-windows-msvc"
        _rehash(descriptor)
        with self.assertRaisesRegex(common.CodecV2Error, "target is unsupported"):
            bridge.decode_descriptor(common.canonical_bytes(descriptor))

    def test_contract_hash_must_match_the_executing_checkout(self) -> None:
        payload = _payload()
        descriptor = bridge.descriptor_from_payload(payload)
        descriptor["consumer_contract_sha256"] = "a" * 64
        descriptor["descriptor_sha256"] = bridge.descriptor_sha256(descriptor)
        with self.assertRaisesRegex(common.CodecV2Error, "executing checkout"):
            bridge.validate_bridge(
                common.canonical_bytes(descriptor), bundle_root=Path("/tmp/bridge-root")
            )

    def test_duplicate_float_depth_and_self_hash_fail(self) -> None:
        descriptor = bridge.descriptor_from_payload(_payload())
        data = common.canonical_bytes(descriptor)
        duplicate = data.replace(
            b'{"candidate_promotion_claim":false,',
            b'{"candidate_promotion_claim":false,"candidate_promotion_claim":false,',
            1,
        )
        with self.assertRaisesRegex(common.CodecV2Error, "duplicate JSON key"):
            bridge.decode_descriptor(duplicate)

        floating = data.replace(b'"schema_version":1', b'"schema_version":1.0', 1)
        with self.assertRaisesRegex(common.CodecV2Error, "floating-point"):
            bridge.decode_descriptor(floating)

        deep = b'{"nested":' + b"[" * 300 + b"0" + b"]" * 300 + b"}"
        with self.assertRaisesRegex(common.CodecV2Error, "depth|parse"):
            bridge.decode_descriptor(deep)

        descriptor["descriptor_sha256"] = "b" * 64
        with self.assertRaisesRegex(common.CodecV2Error, "self-hash"):
            bridge.decode_descriptor(common.canonical_bytes(descriptor))

    @unittest.skipIf(jsonschema is None, "optional jsonschema package is unavailable")
    def test_schema_accepts_only_the_diagnostic_descriptor_shape(self) -> None:
        schema = json.loads((ROOT / bridge.SCHEMA_PATH).read_text())
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        descriptor = bridge.descriptor_from_payload(_payload())
        validator_class(schema).validate(descriptor)
        promoted = copy.deepcopy(descriptor)
        promoted["promotion_evidence_eligible"] = True
        self.assertTrue(list(validator_class(schema).iter_errors(promoted)))

    def test_external_v4_bundle_when_explicitly_supplied(self) -> None:
        root_value = os.environ.get("BG_DESTROYER_SOURCE_BUILD_BUNDLE")
        report_value = os.environ.get("BG_DESTROYER_SOURCE_BUILD_REPORT")
        if root_value is None or report_value is None:
            self.skipTest("external source-build evidence was not explicitly supplied")
        root = Path(root_value)
        report = Path(report_value)
        payload = source_build.validate_source_build_payload_v1(report, root)
        descriptor = bridge.descriptor_from_payload(payload)
        result = bridge.validate_bridge(common.canonical_bytes(descriptor), bundle_root=root)
        self.assertEqual(result.report_sha256, payload.report_sha256)
        self.assertEqual(result.disposition, bridge.DISPOSITION)


class SourceBuildBoundedJsonTests(unittest.TestCase):
    def test_source_build_parser_turns_deep_recursion_into_a_typed_error(self) -> None:
        deep = b"[" * 4000 + b"0" + b"]" * 4000 + b"\n"
        with self.assertRaisesRegex(
            source_build.SourceBuildValidationError, "bounded JSON|depth"
        ):
            source_build.decode_canonical_json(deep, "deep source-build JSON")


if __name__ == "__main__":
    unittest.main()
