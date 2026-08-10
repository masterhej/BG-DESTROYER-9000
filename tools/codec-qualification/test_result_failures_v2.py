from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import jsonschema
except ModuleNotFoundError:  # Optional: authoritative validators use only the stdlib.
    jsonschema = None

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_validate_run_v2 import (  # noqa: E402
    ROOT,
    Bundle,
    _pixel_facts,
    _process_options,
    _receipt,
    _rehash_attestation,
    _timing,
    _write,
)

import codec_v2 as common  # noqa: E402
import validate_fixture_manifest_v2 as fixtures  # noqa: E402
import validate_run_v2 as runs  # noqa: E402


def _failure(kind: str, *, error_code: str | None = None) -> dict[str, object]:
    return {
        "kind": kind,
        "stage": runs.FAILURE_STAGES[kind],
        "error_code": kind if error_code is None else error_code,
        "message": f"Synthetic evidence for {kind}.",
    }


def _decode(bundle: Bundle, context: runs.DescriptorContext, attestation: dict) -> dict:
    _rehash_attestation(attestation)
    return runs.decode_attestation(
        common.canonical_bytes(attestation),
        context=context,
        result_root=bundle.result_root,
    )


def _replace_artifact_bytes(bundle: Bundle, artifact: dict, data: bytes) -> None:
    (bundle.result_root / artifact["path"]).write_bytes(data)
    artifact["sha256"] = hashlib.sha256(data).hexdigest()
    artifact["size_bytes"] = len(data)


def _attestation_for_results(
    bundle: Bundle,
    context: runs.DescriptorContext,
    results: list[dict],
    *,
    finish: str = "2026-08-09T12:00:01.000Z",
    duration: int = 1000,
) -> dict:
    descriptor = context.descriptor
    statuses = [result["status"] for result in results]
    if all(status == "passed" for status in statuses):
        run_status = "passed"
    elif any(status in {"failed", "error"} for status in statuses):
        run_status = "failed"
    else:
        run_status = "incomplete"
    attestation = {
        "schema_version": 2,
        "attestation_id": runs.ATTESTATION_ID,
        "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
        "attestation_sha256": "0" * 64,
        "qualification_only": True,
        "candidate_promotion_claim": False,
        "run_id": f"bgdcq2-{context.descriptor_sha256}",
        "run_descriptor": {
            "sha256": context.descriptor_sha256,
            "size_bytes": len(context.descriptor_bytes),
        },
        "resolved_identity": {
            "candidate_id": descriptor["candidate"]["candidate_id"],
            "candidate_record_sha256": descriptor["candidate"]["candidate_record_sha256"],
            "candidate_contract_sha256": descriptor["candidate"]["candidate_contract_sha256"],
            "registry_sha256": descriptor["candidate"]["registry"]["sha256"],
            "fixture_manifest_sha256": descriptor["fixtures"]["manifest"]["sha256"],
            "fixture_artifact_root_sha256": descriptor["fixtures"]["artifact_root_sha256"],
            "producer_revision": descriptor["producer"]["application_revision"],
            "runner_sha256": descriptor["producer"]["runner"]["sha256"],
            "runner_build_manifest_sha256": descriptor["producer"]["runner_build_manifest"]["sha256"],
            "target": descriptor["producer"]["target"],
            "runtime_sha256": context.build.manifest["runtime_sha256"],
            "execution_options_sha256": descriptor["execution_options_sha256"],
        },
        "timing": {
            "started_at_utc": "2026-08-09T12:00:00.000Z",
            "finished_at_utc": finish,
            "duration_milliseconds": duration,
        },
        "coverage": {
            "fixture_status": descriptor["fixtures"]["fixture_status"],
            "required_case_count": len(results),
            "reported_case_count": len(results),
            "all_required_cases_reported": True,
            "fixture_definition_complete": False,
        },
        "case_results_sha256": runs.case_results_sha256(results),
        "result_artifacts_root_contract": runs.RESULT_ROOT_CONTRACT,
        "result_artifacts_root_sha256": runs.result_artifact_root_sha256(results),
        "run_status": run_status,
        "promotion_evidence_eligible": False,
        "independent_implementation_review_complete": False,
        "case_results": results,
    }
    attestation["attestation_sha256"] = runs.attestation_sha256(attestation)
    return attestation


def _make_decode_context(bundle: Bundle) -> runs.DescriptorContext:
    input_container = {
        "artifact_id": "decode-input-container",
        "role": "input-container",
        **_write(
            bundle.fixture_root,
            "media/decode-input.avif",
            b"synthetic decode input avif container\n",
        ),
        "media_type": "image/avif",
        "generator_id": "container-generator",
        "license_id": "synthetic-license",
    }
    reference_receipt = _receipt(
        generator=bundle.reference_generator,
        input_artifact=input_container,
        input_role="input-container",
        rgba_artifact_id="expected-rgba",
        rgba=bundle.source_rgba,
        alpha_artifact_id="expected-alpha",
        facts=bundle.oriented_facts,
    )
    receipt_artifact = {
        "artifact_id": "decode-input-receipt",
        "role": "independent-decode-receipt",
        **_write(
            bundle.fixture_root,
            "receipts/decode-input.json",
            common.canonical_bytes(reference_receipt),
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
            "pixel_facts": bundle.oriented_facts,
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
    manifest = copy.deepcopy(bundle.fixture_manifest)
    manifest["artifacts"].extend([input_container, receipt_artifact])
    manifest["artifacts"].sort(key=lambda artifact: artifact["artifact_id"])
    manifest["cases"] = [case]
    manifest["coverage"] = {
        "avif-decode": {
            "case_ids": ["accepted-decode"],
            "accepted": ["irot-and-imir"],
            "rejected": [],
            "complete": False,
        },
        "avif-encode": {"case_ids": [], "accepted": [], "rejected": [], "complete": False},
        "heif-decode": {"case_ids": [], "accepted": [], "rejected": [], "complete": False},
    }
    manifest_bytes = common.canonical_bytes(manifest)
    fixture_path = bundle.input_root / bundle.fixture_binding["path"]
    fixture_path.write_bytes(manifest_bytes)
    fixture_binding = {
        "path": bundle.fixture_binding["path"],
        "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "size_bytes": len(manifest_bytes),
    }
    bundle.descriptor["fixtures"].update(
        {
            "manifest": fixture_binding,
            "artifact_root_sha256": fixtures.artifact_root_sha256(manifest),
            "lane": "avif-decode",
            "required_case_ids": ["accepted-decode"],
        }
    )
    invocations = [
        {
            "case_id": "accepted-decode",
            "execution_request_sha256": case["execution_request_sha256"],
            "candidate_process": _process_options(),
            "independent_decode": None,
        }
    ]
    bundle.descriptor["execution_options"]["case_invocations"] = invocations
    bundle.descriptor["execution_options_sha256"] = common.canonical_digest(
        runs.OPTIONS_CONTRACT, bundle.descriptor["execution_options"]
    )
    descriptor_bytes = common.canonical_bytes(bundle.descriptor)
    return runs.decode_descriptor(descriptor_bytes, input_root=bundle.input_root)


class TruthfulResultV2Tests(unittest.TestCase):
    def test_wrong_candidate_decode_pixels_are_a_proven_failed_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = _make_decode_context(bundle)
            observed = bytearray(bundle.source_rgba)
            observed[1] ^= 17
            observed = bytes(observed)
            rgba = {
                "artifact_id": "decode-rgba",
                "role": "observed-rgba",
                **_write(bundle.result_root, "accepted-decode/observed.rgba", observed),
                "media_type": "application/x-bgd-rgba8",
            }
            alpha = {
                "artifact_id": "decode-alpha",
                "role": "observed-alpha",
                **_write(bundle.result_root, "accepted-decode/observed.alpha", observed[3::4]),
                "media_type": "application/x-bgd-alpha8",
            }
            result = {
                "case_id": "accepted-decode",
                "status": "failed",
                "observed_outcome": "decoded-rgba8",
                "artifacts": sorted([rgba, alpha], key=lambda artifact: artifact["artifact_id"]),
                "pixel_facts": _pixel_facts(
                    observed, contract="oriented-straight-rgba8-v1"
                ),
                "comparison": {
                    "dimensions_exact": True,
                    "alpha_exact": True,
                    "hidden_rgb_exact": False,
                    "max_rgb_channel_delta": 15,
                    "rgb_absolute_error_sum": 15,
                },
                "rejection": None,
                "failure": _failure("decoded-pixels-mismatch"),
                "candidate_execution": {
                    "execution_request_sha256": context.cases["accepted-decode"][
                        "execution_request_sha256"
                    ],
                    "process_options_sha256": _process_options()["options_sha256"],
                    "timing": _timing(),
                    "exit": {"kind": "success", "code": 0, "signal": None, "timed_out": False},
                },
                "independent_decode": None,
            }
            attestation = _attestation_for_results(bundle, context, [result])
            self.assertEqual(_decode(bundle, context, attestation)["run_status"], "failed")

            result["failure"] = _failure("unexpected-success")
            with self.assertRaisesRegex(common.CodecV2Error, "recomputed outcome"):
                _decode(bundle, context, attestation)

    def test_wrong_independent_pixels_and_bounds_are_recomputed(self) -> None:
        for wrong_bounds in (False, True):
            with self.subTest(wrong_bounds=wrong_bounds):
                with tempfile.TemporaryDirectory() as directory:
                    bundle = Bundle(Path(directory))
                    context = bundle.context()
                    attestation = bundle.attestation(context)
                    result = attestation["case_results"][0]
                    artifacts = {artifact["role"]: artifact for artifact in result["artifacts"]}
                    observed = bytearray(bundle.source_rgba)
                    if not wrong_bounds:
                        observed[5] ^= 19
                    observed = bytes(observed)
                    _replace_artifact_bytes(bundle, artifacts["observed-rgba"], observed)
                    _replace_artifact_bytes(bundle, artifacts["observed-alpha"], observed[3::4])
                    facts = _pixel_facts(observed, contract="oriented-straight-rgba8-v1")
                    if wrong_bounds:
                        facts["width"] = 1
                        facts["height"] = 4
                    result_receipt = _receipt(
                        generator=bundle.reference_generator,
                        input_artifact=artifacts["candidate-container"],
                        input_role="candidate-container",
                        rgba_artifact_id=artifacts["observed-rgba"]["artifact_id"],
                        rgba=observed,
                        alpha_artifact_id=artifacts["observed-alpha"]["artifact_id"],
                        facts=facts,
                        timing=_timing(
                            "2026-08-09T12:00:01.000Z",
                            "2026-08-09T12:00:02.000Z",
                        ),
                    )
                    receipt_bytes = common.canonical_bytes(result_receipt)
                    _replace_artifact_bytes(
                        bundle, artifacts["independent-decode-receipt"], receipt_bytes
                    )
                    result["status"] = "failed"
                    result["pixel_facts"] = facts
                    result["comparison"] = {
                        "dimensions_exact": not wrong_bounds,
                        "alpha_exact": not wrong_bounds,
                        "hidden_rgb_exact": not wrong_bounds,
                        "max_rgb_channel_delta": 0 if wrong_bounds else 17,
                        "rgb_absolute_error_sum": 0 if wrong_bounds else 17,
                    }
                    result["failure"] = _failure(
                        "independent-decoded-pixels-mismatch"
                    )
                    attestation["run_status"] = "failed"
                    self.assertEqual(
                        _decode(bundle, context, attestation)["run_status"], "failed"
                    )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            accepted = attestation["case_results"][0]
            accepted["status"] = "failed"
            accepted["failure"] = _failure("independent-decoded-pixels-mismatch")
            attestation["run_status"] = "failed"
            with self.assertRaisesRegex(common.CodecV2Error, "cannot be labeled failed"):
                _decode(bundle, context, attestation)

    def test_accepted_unexpected_rejection_and_rejected_mismatch_are_failed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            accepted = attestation["case_results"][0]
            accepted.update(
                {
                    "status": "failed",
                    "observed_outcome": "typed-rejection",
                    "artifacts": [],
                    "pixel_facts": None,
                    "comparison": None,
                    "rejection": {
                        "error_code": "unexpected-option-rejection",
                        "stage": "encode-options",
                        "full_decode_started": False,
                        "partial_output_created": False,
                    },
                    "failure": _failure("unexpected-typed-rejection"),
                    "independent_decode": None,
                }
            )
            accepted["candidate_execution"]["exit"] = {
                "kind": "typed-rejection",
                "code": 0,
                "signal": None,
                "timed_out": False,
            }
            attestation["run_status"] = "failed"
            self.assertEqual(_decode(bundle, context, attestation)["run_status"], "failed")

            accepted["rejection"]["partial_output_created"] = True
            with self.assertRaisesRegex(common.CodecV2Error, "partial output"):
                _decode(bundle, context, attestation)
            accepted["rejection"]["partial_output_created"] = False
            accepted["rejection"]["full_decode_started"] = True
            with self.assertRaisesRegex(common.CodecV2Error, "encoder rejection"):
                _decode(bundle, context, attestation)
            accepted["rejection"]["full_decode_started"] = False
            accepted["rejection"]["stage"] = "decode"
            with self.assertRaisesRegex(common.CodecV2Error, "case entrypoint"):
                _decode(bundle, context, attestation)

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            rejected = attestation["case_results"][1]
            rejected["status"] = "failed"
            rejected["rejection"]["error_code"] = "different-typed-rejection"
            rejected["failure"] = _failure("typed-rejection-mismatch")
            attestation["run_status"] = "failed"
            self.assertEqual(_decode(bundle, context, attestation)["run_status"], "failed")

            rejected["rejection"]["full_decode_started"] = True
            with self.assertRaisesRegex(common.CodecV2Error, "encoder rejection"):
                _decode(bundle, context, attestation)
            rejected["rejection"]["full_decode_started"] = False
            rejected["rejection"]["partial_output_created"] = True
            with self.assertRaisesRegex(common.CodecV2Error, "partial output"):
                _decode(bundle, context, attestation)
            rejected["rejection"]["partial_output_created"] = False
            rejected["rejection"] = copy.deepcopy(
                bundle.fixture_cases[1]["expected"]["rejection"]
            )
            with self.assertRaisesRegex(common.CodecV2Error, "strict passed result"):
                _decode(bundle, context, attestation)

    def test_observed_rejection_safety_invariants_are_closed(self) -> None:
        safe = {
            "error_code": "synthetic-rejection",
            "stage": "decode",
            "full_decode_started": False,
            "partial_output_created": False,
        }
        partial = {**safe, "partial_output_created": True}
        with self.assertRaisesRegex(common.CodecV2Error, "partial output"):
            runs._validate_rejection(
                partial,
                "partial rejection",
                gate="avif-decode",
                semantic_classes=("truncated-or-malformed",),
            )

        encode_full = {**safe, "stage": "encode", "full_decode_started": True}
        with self.assertRaisesRegex(common.CodecV2Error, "encoder rejection"):
            runs._validate_rejection(
                encode_full,
                "encode rejection",
                gate="avif-encode",
            )

        probe_full = {**safe, "stage": "container-probe", "full_decode_started": True}
        with self.assertRaisesRegex(common.CodecV2Error, "container-probe rejection"):
            runs._validate_rejection(
                probe_full,
                "probe rejection",
                gate="avif-decode",
                semantic_classes=("truncated-or-malformed",),
            )

        decode_full = {**safe, "full_decode_started": True}
        with self.assertRaisesRegex(common.CodecV2Error, "reject before full decode"):
            runs._validate_rejection(
                decode_full,
                "unsupported decode rejection",
                gate="avif-decode",
                semantic_classes=("unsupported-profile",),
            )
        self.assertEqual(
            runs._validate_rejection(
                decode_full,
                "truncated decode rejection",
                gate="avif-decode",
                semantic_classes=("truncated-or-malformed",),
            ),
            decode_full,
        )

        wrong_stage = {**safe, "stage": "encode-options"}
        with self.assertRaisesRegex(common.CodecV2Error, "case entrypoint"):
            runs._validate_rejection(
                wrong_stage,
                "wrong-stage rejection",
                gate="avif-decode",
                semantic_classes=("truncated-or-malformed",),
            )

    def test_rejected_case_unexpected_clean_success_requires_stage_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            rejected = attestation["case_results"][1]
            container = {
                "artifact_id": "rejected-container",
                "role": "candidate-container",
                **_write(
                    bundle.result_root,
                    "rejected-quality/candidate.avif",
                    b"unexpected candidate container\n",
                ),
                "media_type": "image/avif",
            }
            rejected.update(
                {
                    "status": "failed",
                    "observed_outcome": "encoded-container",
                    "artifacts": [container],
                    "rejection": None,
                    "failure": _failure("unexpected-success"),
                }
            )
            rejected["candidate_execution"]["exit"] = {
                "kind": "success",
                "code": 0,
                "signal": None,
                "timed_out": False,
            }
            attestation["run_status"] = "failed"
            self.assertEqual(_decode(bundle, context, attestation)["run_status"], "failed")

            rejected["artifacts"] = []
            with self.assertRaisesRegex(common.CodecV2Error, "required stage artifacts"):
                _decode(bundle, context, attestation)

    def test_candidate_process_failure_remains_error_and_timeout_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            accepted = attestation["case_results"][0]
            accepted.update(
                {
                    "status": "error",
                    "observed_outcome": "runner-error",
                    "artifacts": [],
                    "pixel_facts": None,
                    "comparison": None,
                    "rejection": None,
                    "failure": _failure("candidate-process-error", error_code="exit-error"),
                    "independent_decode": None,
                }
            )
            accepted["candidate_execution"]["exit"] = {
                "kind": "exit-error",
                "code": 7,
                "signal": None,
                "timed_out": False,
            }
            attestation["run_status"] = "failed"
            self.assertEqual(_decode(bundle, context, attestation)["run_status"], "failed")

            accepted["status"] = "failed"
            with self.assertRaisesRegex(common.CodecV2Error, "must remain an error"):
                _decode(bundle, context, attestation)

        timeout = 30_000
        exact = {
            "started_at_utc": "2026-08-09T12:00:00.000Z",
            "finished_at_utc": "2026-08-09T12:00:30.000Z",
            "duration_milliseconds": timeout,
        }
        timeout_exit = {"kind": "timeout", "code": None, "signal": None, "timed_out": True}
        runs._validate_process_timing(exact, timeout_exit, timeout=timeout, label="timeout")
        with self.assertRaisesRegex(common.CodecV2Error, "shorter than"):
            runs._validate_process_timing(
                {**exact, "duration_milliseconds": timeout - 1},
                timeout_exit,
                timeout=timeout,
                label="timeout",
            )
        with self.assertRaisesRegex(common.CodecV2Error, "cleanup grace"):
            runs._validate_process_timing(
                {
                    **exact,
                    "duration_milliseconds": timeout
                    + runs.TIMEOUT_CLEANUP_GRACE_MILLISECONDS
                    + 1,
                },
                timeout_exit,
                timeout=timeout,
                label="timeout",
            )
        with self.assertRaisesRegex(common.CodecV2Error, "non-timeout duration"):
            runs._validate_process_timing(
                {**exact, "duration_milliseconds": timeout + 1},
                {"kind": "success", "code": 0, "signal": None, "timed_out": False},
                timeout=timeout,
                label="success",
            )

    def test_post_encode_decoder_failure_is_tagged_and_descriptor_bound(self) -> None:
        for exit_kind, status, failure_kind in (
            ("typed-rejection", "failed", "independent-decode-rejection"),
            ("exit-error", "error", "independent-decode-error"),
        ):
            with self.subTest(exit_kind=exit_kind):
                with tempfile.TemporaryDirectory() as directory:
                    bundle = Bundle(Path(directory))
                    context = bundle.context()
                    attestation = bundle.attestation(context)
                    accepted = attestation["case_results"][0]
                    container = next(
                        artifact
                        for artifact in accepted["artifacts"]
                        if artifact["role"] == "candidate-container"
                    )
                    configured = context.invocations["accepted-encode"]["independent_decode"]
                    failure = _failure(failure_kind, error_code=exit_kind)
                    independent = {
                        "kind": "failed",
                        "candidate_container_artifact_id": container["artifact_id"],
                        "generator": {
                            key: copy.deepcopy(configured[key])
                            for key in runs.INDEPENDENT_GENERATOR_FIELDS
                        },
                        "process": copy.deepcopy(configured["process"]),
                        "timing": _timing(
                            "2026-08-09T12:00:01.000Z",
                            "2026-08-09T12:00:02.000Z",
                        ),
                        "exit": {
                            "kind": exit_kind,
                            "code": 0 if exit_kind == "typed-rejection" else 9,
                            "signal": None,
                            "timed_out": False,
                        },
                        "failure": copy.deepcopy(failure),
                    }
                    accepted.update(
                        {
                            "status": status,
                            "observed_outcome": "independent-decode-failure",
                            "artifacts": [container],
                            "pixel_facts": None,
                            "comparison": None,
                            "rejection": None,
                            "failure": failure,
                            "independent_decode": independent,
                        }
                    )
                    attestation["run_status"] = "failed"
                    self.assertEqual(
                        _decode(bundle, context, attestation)["run_status"], "failed"
                    )

                    independent["generator"]["protocol_id"] = "drifted-protocol"
                    with self.assertRaisesRegex(common.CodecV2Error, "generator identity drift"):
                        _decode(bundle, context, attestation)

                    independent["generator"]["protocol_id"] = configured["protocol_id"]
                    accepted["artifacts"].append(
                        next(
                            artifact
                            for artifact in bundle.attestation(context)["case_results"][0][
                                "artifacts"
                            ]
                            if artifact["role"] == "independent-decode-receipt"
                        )
                    )
                    accepted["artifacts"].sort(key=lambda artifact: artifact["artifact_id"])
                    with self.assertRaisesRegex(common.CodecV2Error, "required stage artifacts"):
                        _decode(bundle, context, attestation)

    def test_not_run_has_no_candidate_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            accepted = attestation["case_results"][0]
            accepted.update(
                {
                    "status": "not-run",
                    "observed_outcome": "not-run",
                    "artifacts": [],
                    "pixel_facts": None,
                    "comparison": None,
                    "rejection": None,
                    "failure": _failure("not-run"),
                    "candidate_execution": None,
                    "independent_decode": None,
                }
            )
            attestation["run_status"] = "incomplete"
            self.assertEqual(_decode(bundle, context, attestation)["run_status"], "incomplete")

            accepted["candidate_execution"] = copy.deepcopy(
                attestation["case_results"][1]["candidate_execution"]
            )
            with self.assertRaisesRegex(common.CodecV2Error, "must not contain"):
                _decode(bundle, context, attestation)

    @unittest.skipIf(jsonschema is None, "optional jsonschema package is unavailable")
    def test_schema_accepts_tagged_independent_failure_and_rejects_stage_drift(self) -> None:
        schema = json.loads(
            (ROOT / "codecs/qualification/v2/result-attestation.schema.json").read_text()
        )
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            failure = _failure("independent-decode-error", error_code="exit-error")
            accepted = attestation["case_results"][0]
            container = next(
                artifact for artifact in accepted["artifacts"] if artifact["role"] == "candidate-container"
            )
            configured = context.invocations["accepted-encode"]["independent_decode"]
            accepted.update(
                {
                    "status": "error",
                    "observed_outcome": "independent-decode-failure",
                    "artifacts": [container],
                    "pixel_facts": None,
                    "comparison": None,
                    "rejection": None,
                    "failure": failure,
                    "independent_decode": {
                        "kind": "failed",
                        "candidate_container_artifact_id": container["artifact_id"],
                        "generator": {
                            key: copy.deepcopy(configured[key])
                            for key in runs.INDEPENDENT_GENERATOR_FIELDS
                        },
                        "process": copy.deepcopy(configured["process"]),
                        "timing": _timing(
                            "2026-08-09T12:00:01.000Z",
                            "2026-08-09T12:00:02.000Z",
                        ),
                        "exit": {
                            "kind": "exit-error",
                            "code": 9,
                            "signal": None,
                            "timed_out": False,
                        },
                        "failure": copy.deepcopy(failure),
                    },
                }
            )
            attestation["run_status"] = "failed"
            _rehash_attestation(attestation)
            validator = validator_class(schema)
            validator.validate(attestation)
            accepted["failure"]["stage"] = "scheduling"
            with self.assertRaises(jsonschema.ValidationError):
                validator.validate(attestation)


if __name__ == "__main__":
    unittest.main()
