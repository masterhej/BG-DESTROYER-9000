#!/usr/bin/env python3
"""Validate diagnostic codec run/result contracts v2.

V2 statically cross-binds a candidate AVIF container to raw planes through a
separately bound decoder receipt.  It does not execute a runner or establish a
human-reviewed independent implementation, and every accepted result remains
promotion-ineligible.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Any

import codec_v2 as common
import codec_candidate_contract_v1 as candidate_contract
import validate_fixture_manifest_v2 as fixture_validator
import validate_independent_decode_receipt_v2 as receipt_validator
import validate_registry as registry_validator
import validate_runner_build_manifest_v2 as build_validator


DESCRIPTOR_ID = "bgd-codec-qualification-run-v2"
ATTESTATION_ID = "bgd-codec-result-attestation-v2"
OPTIONS_CONTRACT = "bgd-codec-execution-options-v2"
PROCESS_CONTRACT = "bgd-codec-bounded-process-options-v1"
INDEPENDENCE_CONTRACT = "bgd-codec-structural-independence-relation-v1"
CASE_INDEX_CONTRACT = "bgd-codec-case-result-index-v2"
RESULT_ROOT_CONTRACT = "bgd-codec-result-artifact-root-v2"
MAX_RESULT_BOUND_FILES = 40_000
MAX_RESULT_BOUND_BYTES = 8 * 1024 * 1024 * 1024
MAX_DESCRIPTOR_BOUND_FILES = 4
MAX_DESCRIPTOR_BOUND_BYTES = 4 * 1024 * 1024 * 1024
TIMEOUT_CLEANUP_GRACE_MILLISECONDS = 5_000
MAX_STAGE_DURATION_MILLISECONDS = 3_600_000 + TIMEOUT_CLEANUP_GRACE_MILLISECONDS

DESCRIPTOR_FIELDS = {
    "schema_version",
    "descriptor_id",
    "canonical_hash_contract",
    "qualification_only",
    "run_mode",
    "candidate",
    "fixtures",
    "producer",
    "execution_options",
    "execution_options_sha256",
}
CANDIDATE_FIELDS = {
    "registry",
    "registry_id",
    "candidate_id",
    "candidate_record_sha256",
    "candidate_contract_id",
    "candidate_contract_sha256",
    "format_family",
}
FIXTURE_FIELDS = {
    "manifest",
    "manifest_id",
    "artifact_root_path",
    "artifact_root_contract",
    "artifact_root_sha256",
    "lane",
    "fixture_status",
    "required_case_ids",
}
PRODUCER_FIELDS = {
    "application_revision",
    "runner",
    "runner_build_manifest",
    "target",
    "profile",
}
OPTIONS_FIELDS = {
    "contract_id",
    "network_access",
    "system_codec_access",
    "process_isolation",
    "case_invocations",
}
INVOCATION_FIELDS = {
    "case_id",
    "execution_request_sha256",
    "candidate_process",
    "independent_decode",
}
PROCESS_FIELDS = {
    "environment",
    "network_access",
    "system_codec_access",
    "process_isolation",
    "timeout_milliseconds",
    "address_space_limit_bytes",
    "worker_limit",
}
PROCESS_BINDING_FIELDS = {"options", "options_sha256"}
INDEPENDENT_FIELDS = {
    "generator_id",
    "implementation_family",
    "immutable_revision",
    "source_archive_sha256",
    "protocol_id",
    "executable",
    "recipe",
    "process",
    "structural_independence_relation",
    "structural_independence_sha256",
}
HASH_SIZE_FIELDS = {"sha256", "size_bytes"}

ATTESTATION_FIELDS = {
    "schema_version",
    "attestation_id",
    "self_hash_contract",
    "attestation_sha256",
    "qualification_only",
    "candidate_promotion_claim",
    "run_id",
    "run_descriptor",
    "resolved_identity",
    "timing",
    "coverage",
    "case_results_sha256",
    "result_artifacts_root_contract",
    "result_artifacts_root_sha256",
    "run_status",
    "promotion_evidence_eligible",
    "independent_implementation_review_complete",
    "case_results",
}
RESOLVED_FIELDS = {
    "candidate_id",
    "candidate_record_sha256",
    "candidate_contract_sha256",
    "registry_sha256",
    "fixture_manifest_sha256",
    "fixture_artifact_root_sha256",
    "producer_revision",
    "runner_sha256",
    "runner_build_manifest_sha256",
    "target",
    "runtime_sha256",
    "execution_options_sha256",
}
COVERAGE_FIELDS = {
    "fixture_status",
    "required_case_count",
    "reported_case_count",
    "all_required_cases_reported",
    "fixture_definition_complete",
}
CASE_RESULT_FIELDS = {
    "case_id",
    "status",
    "observed_outcome",
    "artifacts",
    "pixel_facts",
    "comparison",
    "rejection",
    "failure",
    "candidate_execution",
    "independent_decode",
}
ARTIFACT_FIELDS = {
    "artifact_id",
    "role",
    "path",
    "sha256",
    "size_bytes",
    "media_type",
}
CANDIDATE_EXECUTION_FIELDS = {
    "execution_request_sha256",
    "process_options_sha256",
    "timing",
    "exit",
}
EXIT_FIELDS = {"kind", "code", "signal", "timed_out"}
INDEPENDENT_RESULT_FIELDS = {
    "kind",
    "receipt_artifact_id",
    "candidate_container_artifact_id",
    "decoded_rgba_artifact_id",
    "decoded_alpha_artifact_id",
}
INDEPENDENT_FAILURE_FIELDS = {
    "kind",
    "candidate_container_artifact_id",
    "generator",
    "process",
    "timing",
    "exit",
    "failure",
}
INDEPENDENT_GENERATOR_FIELDS = {
    "generator_id",
    "implementation_family",
    "immutable_revision",
    "source_archive_sha256",
    "protocol_id",
    "executable",
    "recipe",
}
COMPARISON_FIELDS = {
    "dimensions_exact",
    "alpha_exact",
    "hidden_rgb_exact",
    "max_rgb_channel_delta",
    "rgb_absolute_error_sum",
}
REJECTION_FIELDS = {"error_code", "stage", "full_decode_started", "partial_output_created"}
FAILURE_FIELDS = {"kind", "stage", "error_code", "message"}
FAILURE_STAGES = {
    "decoded-pixels-mismatch": "candidate-output-validation",
    "independent-decoded-pixels-mismatch": "independent-output-validation",
    "unexpected-typed-rejection": "candidate-rejection-validation",
    "unexpected-success": "candidate-output-validation",
    "typed-rejection-mismatch": "candidate-rejection-validation",
    "candidate-process-error": "candidate-process",
    "independent-decode-rejection": "independent-decode",
    "independent-decode-error": "independent-decode",
    "not-run": "scheduling",
}
PROCESS_ERROR_EXITS = {"exit-error", "signal", "timeout", "spawn-error"}


def _hash_size(value: Any, label: str) -> dict[str, Any]:
    result = common.exact_object(value, HASH_SIZE_FIELDS, label)
    common.digest(result["sha256"], f"{label}.sha256")
    common.integer(result["size_bytes"], f"{label}.size_bytes", 1, common.MAX_FILE_BYTES)
    return result


def _registry_has_bound_evidence(value: Any) -> bool:
    stack = [value]
    visited = 0
    while stack:
        current = stack.pop()
        visited += 1
        if visited > common.MAX_JSON_NODES:
            raise common.CodecV2Error("candidate registry exceeds the traversal node limit")
        if isinstance(current, dict):
            if common.FILE_BINDING_FIELDS.issubset(current):
                return True
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return False


def _process_options(value: Any, label: str, *, minimum_address_space: int) -> dict[str, Any]:
    binding = common.exact_object(value, PROCESS_BINDING_FIELDS, label)
    options = common.exact_object(binding["options"], PROCESS_FIELDS, f"{label}.options")
    if options["environment"] != []:
        raise common.CodecV2Error(f"{label}.options.environment must be empty")
    if options["network_access"] != "forbidden":
        raise common.CodecV2Error(f"{label}.options.network_access must be forbidden")
    if options["system_codec_access"] != "forbidden":
        raise common.CodecV2Error(f"{label}.options.system_codec_access must be forbidden")
    if options["process_isolation"] != "fresh-process":
        raise common.CodecV2Error(f"{label}.options.process_isolation must be fresh-process")
    common.integer(options["timeout_milliseconds"], f"{label}.options.timeout_milliseconds", 1, 3_600_000)
    address_space = common.integer(
        options["address_space_limit_bytes"],
        f"{label}.options.address_space_limit_bytes",
        1,
        34_359_738_368,
    )
    if address_space < minimum_address_space:
        raise common.CodecV2Error(f"{label} address-space limit is below the candidate contract")
    if common.integer(options["worker_limit"], f"{label}.options.worker_limit", 1, 64) != 1:
        raise common.CodecV2Error(f"{label} worker limit must be 1")
    expected = common.canonical_digest(PROCESS_CONTRACT, options)
    if binding["options_sha256"] != expected:
        raise common.CodecV2Error(f"{label} process-options hash mismatch")
    return binding


def _structural_independence_payload(
    *,
    candidate_identity: dict[str, Any],
    runtime_sha256: str,
    generator: dict[str, Any],
) -> dict[str, Any]:
    return {
        "candidate_id": candidate_identity["candidate_id"],
        "candidate_record_sha256": candidate_identity["candidate_record_sha256"],
        "candidate_contract_sha256": candidate_identity["candidate_contract_sha256"],
        "runner_runtime_sha256": runtime_sha256,
        "generator_id": generator["generator_id"],
        "implementation_family": generator["implementation_family"],
        "immutable_revision": generator["immutable_revision"],
        "source_archive_sha256": generator["source_archive"]["sha256"],
        "executable_sha256": generator["executable"]["sha256"],
        "recipe_sha256": generator["recipe"]["sha256"],
        "protocol_id": generator["protocol_id"],
    }


def _require_structurally_disjoint_reference(
    *,
    generator: dict[str, Any],
    candidate_family_names: set[str],
    candidate_revisions: set[str],
    candidate_material_hashes: set[str],
    label: str,
) -> None:
    generator_material_hashes = {
        generator["source_archive"]["sha256"],
        generator["executable"]["sha256"],
        generator["recipe"]["sha256"],
    }
    if (
        generator["implementation_family"].lower() in candidate_family_names
        or generator["immutable_revision"] in candidate_revisions
        or not generator_material_hashes.isdisjoint(candidate_material_hashes)
    ):
        raise common.CodecV2Error(
            f"{label} independent decoder is not structurally disjoint "
            "from the exact candidate runtime"
        )


class DescriptorContext:
    def __init__(
        self,
        *,
        descriptor: dict[str, Any],
        descriptor_bytes: bytes,
        input_root: common.AnchoredRoot,
        fixture: fixture_validator.FixtureContext,
        candidate: dict[str, Any],
        build: build_validator.RunnerBuildContext,
        cases: dict[str, dict[str, Any]],
        invocations: dict[str, dict[str, Any]],
    ) -> None:
        self.descriptor = descriptor
        self.descriptor_bytes = descriptor_bytes
        self.descriptor_sha256 = hashlib.sha256(descriptor_bytes).hexdigest()
        self.input_root = input_root
        self.fixture = fixture
        self.candidate = candidate
        self.build = build
        self.cases = cases
        self.invocations = invocations


def decode_descriptor(data: bytes, *, input_root: Path | common.AnchoredRoot) -> DescriptorContext:
    descriptor = common.exact_object(
        common.decode_json(data, "run descriptor v2"), DESCRIPTOR_FIELDS, "descriptor"
    )
    if descriptor["schema_version"] != 2 or descriptor["descriptor_id"] != DESCRIPTOR_ID:
        raise common.CodecV2Error("run descriptor v2 identity/version is unsupported")
    if descriptor["canonical_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("run descriptor canonical hash contract is unsupported")
    if descriptor["qualification_only"] is not True or descriptor["run_mode"] != "diagnostic":
        raise common.CodecV2Error("run descriptor v2 must remain diagnostic-only")
    root = input_root if isinstance(input_root, common.AnchoredRoot) else common.AnchoredRoot(input_root, "run input root")
    paths: dict[str, tuple[str, int]] = {}

    candidate_identity = common.exact_object(descriptor["candidate"], CANDIDATE_FIELDS, "candidate")
    fixture_identity = common.exact_object(descriptor["fixtures"], FIXTURE_FIELDS, "fixtures")
    producer = common.exact_object(descriptor["producer"], PRODUCER_FIELDS, "producer")
    common.preflight_binding_budget(
        [
            (candidate_identity["registry"], "candidate.registry", common.MAX_JSON_BYTES),
            (fixture_identity["manifest"], "fixtures.manifest", common.MAX_JSON_BYTES),
            (producer["runner"], "producer.runner", common.MAX_FILE_BYTES),
            (
                producer["runner_build_manifest"],
                "producer.runner_build_manifest",
                common.MAX_JSON_BYTES,
            ),
        ],
        label="run descriptor direct input set",
        maximum_unique_files=MAX_DESCRIPTOR_BOUND_FILES,
        maximum_total_bytes=MAX_DESCRIPTOR_BOUND_BYTES,
    )
    registry_binding, _, registry_bytes = common.read_bound_bytes(
        candidate_identity["registry"], "candidate.registry", root, paths, maximum=common.MAX_JSON_BYTES
    )
    decoded_registry_json = common.decode_json(registry_bytes, "candidate registry")
    if _registry_has_bound_evidence(decoded_registry_json):
        raise common.CodecV2Error(
            "run v2 currently accepts only diagnostic registries without bound evidence files; "
            "an anchored registry-evidence bridge is not implemented"
        )
    try:
        registry = registry_validator.decode_registry(registry_bytes, evidence_root=root.path)
    except registry_validator.CodecRegistryError as error:
        raise common.CodecV2Error(f"bound candidate registry is invalid: {error}") from error
    if candidate_identity["registry_id"] != registry["registry_id"]:
        raise common.CodecV2Error("candidate registry identity mismatch")
    candidate_id = common.identifier(candidate_identity["candidate_id"], "candidate.candidate_id")
    matches = [item for item in registry["candidates"] if item["candidate_id"] == candidate_id]
    if len(matches) != 1:
        raise common.CodecV2Error("candidate does not resolve uniquely")
    candidate = matches[0]
    if candidate_identity["candidate_record_sha256"] != candidate["record_sha256"]:
        raise common.CodecV2Error("candidate record hash mismatch")
    if candidate_identity["candidate_contract_id"] != candidate_contract.CANDIDATE_CONTRACT_ID:
        raise common.CodecV2Error("candidate execution-contract identity is unsupported")
    candidate_contract_hash = candidate_contract.candidate_contract_sha256(candidate)
    if candidate_identity["candidate_contract_sha256"] != candidate_contract_hash:
        raise common.CodecV2Error("candidate execution-contract hash mismatch")
    if candidate_identity["format_family"] != candidate["format_family"] or candidate["format_family"] != "avif":
        raise common.CodecV2Error("run v2 currently accepts only the AVIF qualification candidate")

    _, _, fixture_bytes = common.read_bound_bytes(
        fixture_identity["manifest"], "fixtures.manifest", root, paths, maximum=common.MAX_JSON_BYTES
    )
    fixture_root_relative = common.relative_path(
        fixture_identity["artifact_root_path"], "fixtures.artifact_root_path"
    )
    fixture_root = root.subroot(fixture_root_relative, "fixture artifact root")
    fixture = fixture_validator.decode_manifest(fixture_bytes, artifact_root=fixture_root)
    if fixture_identity["manifest_id"] != fixture_validator.MANIFEST_ID:
        raise common.CodecV2Error("fixture manifest identity mismatch")
    if fixture_identity["artifact_root_contract"] != fixture_validator.ROOT_CONTRACT:
        raise common.CodecV2Error("fixture artifact-root contract is unsupported")
    if fixture_identity["artifact_root_sha256"] != fixture.artifact_root_sha256:
        raise common.CodecV2Error("fixture artifact-root hash mismatch")
    lane = fixture_identity["lane"]
    if lane not in {"avif-decode", "avif-encode"}:
        raise common.CodecV2Error("run v2 currently accepts AVIF lanes only")
    required_capability = "decode" if lane == "avif-decode" else "encode"
    if required_capability not in candidate["capabilities"]:
        raise common.CodecV2Error("candidate does not support the selected lane")
    status = fixture.manifest["fixture_status"][fixture_validator.GATE_TO_STATUS[lane]]
    if fixture_identity["fixture_status"] != status:
        raise common.CodecV2Error("fixture status mismatch")
    required_ids = common.sorted_ids(
        fixture_identity["required_case_ids"], "fixtures.required_case_ids", minimum=1
    )
    lane_cases = {case_id: case for case_id, case in fixture.cases.items() if case["gate"] == lane}
    if not set(required_ids).issubset(lane_cases):
        raise common.CodecV2Error("required case is outside the selected lane")

    common.revision(producer["application_revision"], "producer.application_revision")
    runner_binding, _ = common.validate_file_binding(producer["runner"], "producer.runner", root, paths)
    build_binding, _, build_bytes = common.read_bound_bytes(
        producer["runner_build_manifest"],
        "producer.runner_build_manifest",
        root,
        paths,
        maximum=common.MAX_JSON_BYTES,
    )
    build = build_validator.decode_manifest(build_bytes, input_root=root, paths=paths)
    build_manifest = build.manifest
    if build.runner_binding != runner_binding:
        raise common.CodecV2Error("producer runner differs from the runner-build manifest")
    for key in ("application_revision", "target", "profile"):
        if producer[key] != build_manifest[key]:
            raise common.CodecV2Error(f"producer.{key} differs from runner-build identity")
    runtime = build_manifest["runtime"]
    for key, expected in (
        ("candidate_id", candidate_id),
        ("candidate_record_sha256", candidate["record_sha256"]),
        ("candidate_contract_sha256", candidate_contract_hash),
    ):
        if runtime[key] != expected:
            raise common.CodecV2Error(f"runner runtime {key} differs from candidate identity")
    candidate_components = {item["component_id"]: item for item in candidate["source_components"]}
    if set(build.components) != set(candidate_components):
        raise common.CodecV2Error("runner linked components must exactly match candidate components")
    for component_id, component in candidate_components.items():
        built = build.components[component_id]
        if (
            built["source_revision"] != component["immutable_revision"]
            or built["source_archive_sha256"] != component["source_archive"]["sha256"]
        ):
            raise common.CodecV2Error(f"runner component {component_id!r} source identity drift")
    if sorted(runtime["capabilities"]) != candidate["capabilities"]:
        raise common.CodecV2Error("runner capabilities must exactly match the candidate contract")

    options = common.exact_object(descriptor["execution_options"], OPTIONS_FIELDS, "execution_options")
    if options["contract_id"] != OPTIONS_CONTRACT:
        raise common.CodecV2Error("execution-options contract is unsupported")
    if options["network_access"] != "forbidden" or options["system_codec_access"] != "forbidden":
        raise common.CodecV2Error("run execution must forbid network and system codecs")
    if options["process_isolation"] != "fresh-process-per-stage-per-case":
        raise common.CodecV2Error("run process-isolation contract is unsupported")
    invocations = options["case_invocations"]
    if not isinstance(invocations, list) or len(invocations) != len(required_ids):
        raise common.CodecV2Error("case invocations must cover every required case exactly once")
    minimum_address_space = candidate["decode_contract"]["limits"]["max_rust_rgba_working_set_bytes"]
    resolved_invocations: dict[str, dict[str, Any]] = {}
    candidate_source_hashes = {item["source_archive"]["sha256"] for item in candidate_components.values()}
    candidate_revisions = {item["immutable_revision"] for item in candidate_components.values()}
    candidate_family_names = {
        item["component_id"] for item in candidate_components.values()
    } | {item["name"].lower() for item in candidate_components.values()} | {
        item["role"] for item in candidate_components.values()
    } | {candidate_identity["candidate_id"]}
    candidate_binary_hashes = {runner_binding["sha256"]} | {
        item["artifact"]["sha256"] for item in build.components.values()
    }
    candidate_material_hashes = candidate_source_hashes | candidate_binary_hashes
    for index, raw_invocation in enumerate(invocations):
        label = f"execution_options.case_invocations[{index}]"
        invocation = common.exact_object(raw_invocation, INVOCATION_FIELDS, label)
        case_id = common.identifier(invocation["case_id"], f"{label}.case_id")
        if case_id not in lane_cases or case_id not in required_ids:
            raise common.CodecV2Error(f"{label} references a case outside the descriptor")
        case = lane_cases[case_id]
        reference_generator = None
        if case["disposition"] == "accepted":
            reference_generator = fixture.generators[
                case["expected"]["reference_generator_id"]
            ]
            _require_structurally_disjoint_reference(
                generator=reference_generator,
                candidate_family_names=candidate_family_names,
                candidate_revisions=candidate_revisions,
                candidate_material_hashes=candidate_material_hashes,
                label=label,
            )
        if invocation["execution_request_sha256"] != case["execution_request_sha256"]:
            raise common.CodecV2Error(f"{label} execution-request hash drift")
        candidate_process = _process_options(
            invocation["candidate_process"], f"{label}.candidate_process", minimum_address_space=minimum_address_space
        )
        independent = invocation["independent_decode"]
        needs_independent = lane == "avif-encode" and case["disposition"] == "accepted"
        if not needs_independent:
            if independent is not None:
                raise common.CodecV2Error(f"{label} independent decode is permitted only for accepted encode")
        else:
            independent = common.exact_object(independent, INDEPENDENT_FIELDS, f"{label}.independent_decode")
            generator_id = common.identifier(independent["generator_id"], f"{label}.independent_decode.generator_id")
            expected_generator_id = case["expected"]["reference_generator_id"]
            if generator_id != expected_generator_id:
                raise common.CodecV2Error(f"{label} independent generator drift")
            generator = fixture.generators[generator_id]
            if generator is not reference_generator:
                raise common.CodecV2Error(f"{label} independent generator resolution drift")
            for key in ("implementation_family", "immutable_revision", "protocol_id"):
                if independent[key] != generator[key]:
                    raise common.CodecV2Error(f"{label} independent {key} drift")
            if independent["source_archive_sha256"] != generator["source_archive"]["sha256"]:
                raise common.CodecV2Error(f"{label} independent source archive drift")
            if independent["executable"] != generator["executable"] or independent["recipe"] != generator["recipe"]:
                raise common.CodecV2Error(f"{label} independent executable/recipe drift")
            _process_options(
                independent["process"], f"{label}.independent_decode.process", minimum_address_space=1
            )
            if independent["structural_independence_relation"] != "structurally-disjoint-review-pending":
                raise common.CodecV2Error(f"{label} must retain pending human independence review")
            payload = _structural_independence_payload(
                candidate_identity=candidate_identity,
                runtime_sha256=build_manifest["runtime_sha256"],
                generator=generator,
            )
            expected_hash = common.canonical_digest(INDEPENDENCE_CONTRACT, payload)
            if independent["structural_independence_sha256"] != expected_hash:
                raise common.CodecV2Error(f"{label} structural-independence hash mismatch")
        resolved_invocations[case_id] = invocation
    if list(resolved_invocations) != required_ids:
        raise common.CodecV2Error("case invocations must be sorted by required case ID")
    expected_options_hash = common.canonical_digest(OPTIONS_CONTRACT, options)
    if descriptor["execution_options_sha256"] != expected_options_hash:
        raise common.CodecV2Error("execution-options hash mismatch")
    return DescriptorContext(
        descriptor=descriptor,
        descriptor_bytes=data,
        input_root=root,
        fixture=fixture,
        candidate=candidate,
        build=build,
        cases={case_id: lane_cases[case_id] for case_id in required_ids},
        invocations=resolved_invocations,
    )


def load_descriptor(path: Path, *, input_root: Path) -> DescriptorContext:
    root = common.AnchoredRoot(input_root, "run input root")
    try:
        relative = path.relative_to(root.path).as_posix()
    except ValueError as error:
        raise common.CodecV2Error("run descriptor v2 must be inside its input root") from error
    data = root.file(common.relative_path(relative, "run descriptor path")).read_verified(
        "run descriptor v2", maximum=common.MAX_JSON_BYTES
    )
    return decode_descriptor(data, input_root=root)


def case_results_sha256(results: list[dict[str, Any]]) -> str:
    return common.canonical_digest(CASE_INDEX_CONTRACT, results)


def result_artifact_root_sha256(results: list[dict[str, Any]]) -> str:
    entries = []
    for result in results:
        for artifact in result["artifacts"]:
            entries.append({
                "case_id": result["case_id"],
                "artifact_id": artifact["artifact_id"],
                "role": artifact["role"],
                "path": artifact["path"],
                "sha256": artifact["sha256"],
                "size_bytes": artifact["size_bytes"],
                "media_type": artifact["media_type"],
            })
    entries.sort(key=lambda item: (item["case_id"], item["artifact_id"]))
    return common.canonical_digest(RESULT_ROOT_CONTRACT, entries)


def attestation_sha256(attestation: dict[str, Any]) -> str:
    return common.self_digest(ATTESTATION_ID, attestation, "attestation_sha256")


def _validate_result_artifact(
    value: Any,
    label: str,
    root: common.AnchoredRoot,
    paths: dict[str, tuple[str, int]],
) -> tuple[dict[str, Any], common.AnchoredFile]:
    artifact = common.exact_object(value, ARTIFACT_FIELDS, label)
    common.identifier(artifact["artifact_id"], f"{label}.artifact_id")
    if artifact["role"] not in {
        "candidate-container",
        "observed-rgba",
        "observed-alpha",
        "independent-decode-receipt",
        "diagnostic-log",
    }:
        raise common.CodecV2Error(f"{label}.role is unsupported")
    expected_media = {
        "candidate-container": "image/avif",
        "observed-rgba": "application/x-bgd-rgba8",
        "observed-alpha": "application/x-bgd-alpha8",
        "independent-decode-receipt": "application/vnd.bgd.independent-decode-receipt+json",
    }
    if artifact["role"] in expected_media:
        if artifact["media_type"] != expected_media[artifact["role"]]:
            raise common.CodecV2Error(f"{label} role/media type mismatch")
    elif artifact["media_type"] not in {"text/plain", "application/json"}:
        raise common.CodecV2Error(f"{label} diagnostic-log media type is unsupported")
    binding, path = common.validate_file_binding(
        {key: artifact[key] for key in common.FILE_BINDING_FIELDS},
        label,
        root,
        paths,
        maximum=common.MAX_RESULT_BYTES,
    )
    artifact["path"] = binding["path"]
    return artifact, path


def _validate_exit(value: Any, label: str) -> dict[str, Any]:
    exit_facts = common.exact_object(value, EXIT_FIELDS, label)
    if exit_facts["kind"] not in {
        "success",
        "typed-rejection",
        "exit-error",
        "signal",
        "timeout",
        "spawn-error",
        "not-run",
    }:
        raise common.CodecV2Error(f"{label}.kind is unsupported")
    if exit_facts["code"] is not None:
        common.integer(exit_facts["code"], f"{label}.code", -2_147_483_648, 2_147_483_647)
    if exit_facts["signal"] is not None:
        common.integer(exit_facts["signal"], f"{label}.signal", 1, 255)
    common.boolean(exit_facts["timed_out"], f"{label}.timed_out")
    kind = exit_facts["kind"]
    consistent = False
    if kind in {"success", "typed-rejection"}:
        consistent = (
            exit_facts["code"] == 0
            and exit_facts["signal"] is None
            and exit_facts["timed_out"] is False
        )
    elif kind == "exit-error":
        consistent = (
            exit_facts["code"] is not None
            and exit_facts["code"] != 0
            and exit_facts["signal"] is None
            and exit_facts["timed_out"] is False
        )
    elif kind == "signal":
        consistent = (
            exit_facts["code"] is None
            and exit_facts["signal"] is not None
            and exit_facts["timed_out"] is False
        )
    elif kind == "timeout":
        consistent = (
            exit_facts["code"] is None
            and exit_facts["signal"] is None
            and exit_facts["timed_out"] is True
        )
    elif kind in {"spawn-error", "not-run"}:
        consistent = (
            exit_facts["code"] is None
            and exit_facts["signal"] is None
            and exit_facts["timed_out"] is False
        )
    if not consistent:
        raise common.CodecV2Error(f"{label} {kind} exit facts are inconsistent")
    return exit_facts


def _validate_candidate_execution(
    value: Any,
    label: str,
    *,
    invocation: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    execution = common.exact_object(value, CANDIDATE_EXECUTION_FIELDS, label)
    if execution["execution_request_sha256"] != invocation["execution_request_sha256"]:
        raise common.CodecV2Error(f"{label} execution-request hash drift")
    expected_process_hash = invocation["candidate_process"]["options_sha256"]
    if execution["process_options_sha256"] != expected_process_hash:
        raise common.CodecV2Error(f"{label} process-options hash drift")
    timing = common.validate_timing(
        execution["timing"],
        f"{label}.timing",
        maximum_ms=MAX_STAGE_DURATION_MILLISECONDS,
    )
    timeout = invocation["candidate_process"]["options"]["timeout_milliseconds"]
    exit_facts = _validate_exit(execution["exit"], f"{label}.exit")
    _validate_process_timing(timing, exit_facts, timeout=timeout, label=label)
    return timing, exit_facts


def _validate_process_timing(
    timing: dict[str, Any],
    exit_facts: dict[str, Any],
    *,
    timeout: int,
    label: str,
) -> None:
    duration = timing["duration_milliseconds"]
    if exit_facts["kind"] == "timeout":
        if duration < timeout:
            raise common.CodecV2Error(f"{label} timeout duration is shorter than its declared timeout")
        if duration > timeout + TIMEOUT_CLEANUP_GRACE_MILLISECONDS:
            raise common.CodecV2Error(
                f"{label} timeout duration exceeds the fixed "
                f"{TIMEOUT_CLEANUP_GRACE_MILLISECONDS} ms cleanup grace"
            )
    elif duration > timeout:
        raise common.CodecV2Error(f"{label} non-timeout duration exceeds its declared timeout")


def _validate_declared_comparison(value: Any, label: str, pixels: int) -> dict[str, Any]:
    comparison = common.exact_object(value, COMPARISON_FIELDS, label)
    for key in ("dimensions_exact", "alpha_exact", "hidden_rgb_exact"):
        common.boolean(comparison[key], f"{label}.{key}")
    common.integer(comparison["max_rgb_channel_delta"], f"{label}.max_rgb_channel_delta", 0, 255)
    common.integer(
        comparison["rgb_absolute_error_sum"],
        f"{label}.rgb_absolute_error_sum",
        0,
        pixels * 3 * 255,
    )
    return comparison


def _validate_rejection(
    value: Any,
    label: str,
    *,
    gate: str | None = None,
    semantic_classes: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    rejection = common.exact_object(value, REJECTION_FIELDS, label)
    common.identifier(rejection["error_code"], f"{label}.error_code")
    if rejection["stage"] not in {"container-probe", "decode", "encode-options", "encode"}:
        raise common.CodecV2Error(f"{label}.stage is unsupported")
    if gate is not None:
        allowed_stages = (
            {"encode-options", "encode"}
            if gate == "avif-encode"
            else {"container-probe", "decode"}
        )
        if rejection["stage"] not in allowed_stages:
            raise common.CodecV2Error(f"{label}.stage disagrees with the case entrypoint")
    full_decode_started = common.boolean(
        rejection["full_decode_started"], f"{label}.full_decode_started"
    )
    if rejection["partial_output_created"] is not False:
        raise common.CodecV2Error(f"{label} rejection must not create partial output")
    if gate == "avif-encode" and full_decode_started:
        raise common.CodecV2Error(f"{label} encoder rejection cannot claim a full decode")
    if rejection["stage"] == "container-probe" and full_decode_started:
        raise common.CodecV2Error(
            f"{label} container-probe rejection cannot claim a full decode"
        )
    if full_decode_started and not (
        rejection["stage"] == "decode"
        and "truncated-or-malformed" in semantic_classes
    ):
        raise common.CodecV2Error(
            f"{label} unsupported/resource case must reject before full decode"
        )
    return rejection


def _validate_failure(
    value: Any,
    label: str,
    *,
    expected_kind: str | None = None,
    expected_error_code: str | None = None,
) -> dict[str, Any]:
    failure = common.exact_object(value, FAILURE_FIELDS, label)
    kind = failure["kind"]
    if kind not in FAILURE_STAGES:
        raise common.CodecV2Error(f"{label}.kind is unsupported")
    common.identifier(failure["stage"], f"{label}.stage")
    if failure["stage"] != FAILURE_STAGES[kind]:
        raise common.CodecV2Error(f"{label} kind/stage pair is unsupported")
    common.identifier(failure["error_code"], f"{label}.error_code")
    common.text(failure["message"], f"{label}.message", minimum=12, maximum=4096)
    if expected_kind is not None and kind != expected_kind:
        raise common.CodecV2Error(f"{label}.kind disagrees with the recomputed outcome")
    if expected_error_code is not None and failure["error_code"] != expected_error_code:
        raise common.CodecV2Error(f"{label}.error_code disagrees with the recomputed outcome")
    return failure


def _artifact_binding(artifact: dict[str, Any]) -> dict[str, Any]:
    return {key: artifact[key] for key in common.FILE_BINDING_FIELDS}


def _fixture_reference(
    context: DescriptorContext,
    case: dict[str, Any],
) -> tuple[dict[str, Any], common.AnchoredFile]:
    artifact_id = case["expected"]["rgba_artifact_id"]
    return context.fixture.artifacts[artifact_id], context.fixture.artifact_paths[artifact_id]


def _require_artifact_roles(
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]],
    required_roles: set[str],
    *,
    allow_diagnostic_logs: bool,
    label: str,
) -> dict[str, tuple[dict[str, Any], common.AnchoredFile]]:
    non_diagnostic = [item for item in artifacts.values() if item[0]["role"] != "diagnostic-log"]
    roles = [item[0]["role"] for item in non_diagnostic]
    if set(roles) != required_roles or len(roles) != len(required_roles):
        raise common.CodecV2Error(f"{label} must retain exactly the required stage artifacts")
    if not allow_diagnostic_logs and len(non_diagnostic) != len(artifacts):
        raise common.CodecV2Error(f"{label} passed result cannot retain diagnostic logs")
    return {item[0]["role"]: item for item in non_diagnostic}


def _validate_accepted_clean_output(
    *,
    case_result: dict[str, Any],
    case: dict[str, Any],
    invocation: dict[str, Any],
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]],
    context: DescriptorContext,
    candidate_timing: dict[str, Any],
    label: str,
    allow_diagnostic_logs: bool,
) -> tuple[dict[str, Any] | None, bool]:
    if case_result["rejection"] is not None:
        raise common.CodecV2Error(f"{label} clean accepted output cannot contain a rejection")
    if case_result["observed_outcome"] != case["expected"]["outcome"]:
        raise common.CodecV2Error(f"{label} observed outcome differs from fixture expectation")
    lane = case["gate"]
    expected_roles = {"observed-rgba", "observed-alpha"}
    if lane == "avif-encode":
        expected_roles |= {"candidate-container", "independent-decode-receipt"}
    by_role = _require_artifact_roles(
        artifacts,
        expected_roles,
        allow_diagnostic_logs=allow_diagnostic_logs,
        label=label,
    )
    facts = common.validate_pixel_facts(
        case_result["pixel_facts"],
        f"{label}.pixel_facts",
        expected_contract="oriented-straight-rgba8-v1",
    )
    rgba, rgba_path = by_role["observed-rgba"]
    alpha, alpha_path = by_role["observed-alpha"]
    common.verify_raw_pixel_facts(
        rgba_path,
        alpha_path,
        _artifact_binding(rgba),
        _artifact_binding(alpha),
        facts,
        label,
        maximum=common.MAX_RESULT_BYTES,
    )
    expected_facts = case["expected"]["pixel_facts"]
    expectation_satisfied = all(
        facts[key] == expected_facts[key]
        for key in (
            "pixel_contract",
            "width",
            "height",
            "orientation_contract",
            "color_contract",
            "alpha_contract",
        )
    )

    receipt_timing = None
    if lane == "avif-decode":
        if case_result["independent_decode"] is not None:
            raise common.CodecV2Error(f"{label} decode result must not invent a run-time independent receipt")
        reference, reference_path = _fixture_reference(context, case)
        observed = common.compare_rgba(
            rgba_path,
            _artifact_binding(rgba),
            facts,
            reference_path,
            _artifact_binding(reference),
            expected_facts,
            label,
        )
    else:
        bridge = common.exact_object(
            case_result["independent_decode"], INDEPENDENT_RESULT_FIELDS, f"{label}.independent_decode"
        )
        if bridge["kind"] != "succeeded":
            raise common.CodecV2Error(f"{label} clean output requires a successful independent decode")
        for key in INDEPENDENT_RESULT_FIELDS - {"kind"}:
            common.identifier(bridge[key], f"{label}.independent_decode.{key}")
        container, _ = by_role["candidate-container"]
        receipt_artifact, receipt_path = by_role["independent-decode-receipt"]
        if (
            bridge["candidate_container_artifact_id"] != container["artifact_id"]
            or bridge["receipt_artifact_id"] != receipt_artifact["artifact_id"]
            or bridge["decoded_rgba_artifact_id"] != rgba["artifact_id"]
            or bridge["decoded_alpha_artifact_id"] != alpha["artifact_id"]
        ):
            raise common.CodecV2Error(f"{label} independent-decode artifact references drift")
        receipt_data = receipt_path.read_verified(
            f"{label} independent-decode receipt",
            maximum=common.MAX_JSON_BYTES,
            expected_size=receipt_artifact["size_bytes"],
            expected_sha256=receipt_artifact["sha256"],
        )
        receipt = receipt_validator.decode_receipt(receipt_data)
        receipt_timing = receipt["timing"]
        candidate_finished = common.parse_timestamp(
            candidate_timing["finished_at_utc"],
            f"{label}.candidate_execution.timing.finished_at_utc",
        )
        receipt_started = common.parse_timestamp(
            receipt_timing["started_at_utc"],
            f"{label}.independent_decode.receipt.timing.started_at_utc",
        )
        if receipt_started < candidate_finished:
            raise common.CodecV2Error(
                f"{label} independent decode must start after candidate encode finishes"
            )
        configured = invocation["independent_decode"]
        generator = receipt["generator"]
        if (
            generator["generator_id"] != configured["generator_id"]
            or generator["implementation_family"] != configured["implementation_family"]
            or generator["immutable_revision"] != configured["immutable_revision"]
            or generator["source_archive_sha256"]
            != configured["source_archive_sha256"]
            or generator["protocol_id"] != configured["protocol_id"]
            or generator["executable"]
            != {key: configured["executable"][key] for key in HASH_SIZE_FIELDS}
            or generator["recipe"]
            != {key: configured["recipe"][key] for key in HASH_SIZE_FIELDS}
        ):
            raise common.CodecV2Error(f"{label} receipt generator/executable/recipe/protocol drift")
        receipt_input = receipt["invocation"]["input_container"]
        if receipt_input != {
            "artifact_id": container["artifact_id"],
            "role": "candidate-container",
            "sha256": container["sha256"],
            "size_bytes": container["size_bytes"],
            "media_type": "image/avif",
        }:
            raise common.CodecV2Error(
                f"{label} receipt does not consume the exact candidate-container"
            )
        configured_process = configured["process"]["options"]
        for key in PROCESS_FIELDS:
            if receipt["invocation"][key] != configured_process[key]:
                raise common.CodecV2Error(f"{label} receipt independent process option {key} drift")
        if receipt_timing["duration_milliseconds"] > configured_process["timeout_milliseconds"]:
            raise common.CodecV2Error(
                f"{label} independent-decode duration exceeds its declared timeout"
            )
        receipt_result = receipt["result"]
        if (
            receipt_result["rgba_artifact_id"] != rgba["artifact_id"]
            or receipt_result["rgba_sha256"] != rgba["sha256"]
            or receipt_result["rgba_size_bytes"] != rgba["size_bytes"]
            or receipt_result["alpha_artifact_id"] != alpha["artifact_id"]
            or receipt_result["alpha_sha256"] != alpha["sha256"]
            or receipt_result["alpha_size_bytes"] != alpha["size_bytes"]
            or receipt_result["pixel_facts"] != facts
        ):
            raise common.CodecV2Error(f"{label} receipt does not produce the exact observed planes")
        input_artifact = context.fixture.artifacts[case["input_artifact_id"]]
        input_path = context.fixture.artifact_paths[case["input_artifact_id"]]
        observed = common.compare_rgba(
            rgba_path,
            _artifact_binding(rgba),
            facts,
            input_path,
            _artifact_binding(input_artifact),
            case["input_pixel_facts"],
            label,
        )
    declared = _validate_declared_comparison(
        case_result["comparison"], f"{label}.comparison", facts["width"] * facts["height"]
    )
    if declared != observed:
        raise common.CodecV2Error(f"{label} declared comparison does not match raw bytes")
    allowed = case["expected"]["comparison"]
    expectation_satisfied = expectation_satisfied and (
        observed["dimensions_exact"]
        and observed["alpha_exact"]
        and (
            "hidden-rgb-alpha-zero" not in case["semantic_classes"]
            or observed["hidden_rgb_exact"]
        )
        and observed["max_rgb_channel_delta"] <= allowed["max_rgb_channel_delta"]
        and observed["rgb_absolute_error_sum"] <= allowed["max_rgb_absolute_error_sum"]
    )
    return receipt_timing, expectation_satisfied


def _require_only_diagnostic_logs(
    result: dict[str, Any],
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]],
    *,
    label: str,
) -> None:
    if any(artifact[0]["role"] != "diagnostic-log" for artifact in artifacts.values()):
        raise common.CodecV2Error(f"{label} may retain diagnostic logs only")
    for key in ("pixel_facts", "comparison", "rejection", "independent_decode"):
        if result[key] is not None:
            raise common.CodecV2Error(f"{label} must set {key} to null")


def _validate_typed_rejection_outcome(
    *,
    result: dict[str, Any],
    case: dict[str, Any],
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]],
    label: str,
) -> bool:
    if result["observed_outcome"] != "typed-rejection":
        raise common.CodecV2Error(f"{label} typed-rejection exit must report a typed rejection")
    if any(artifact[0]["role"] != "diagnostic-log" for artifact in artifacts.values()):
        raise common.CodecV2Error(f"{label} typed rejection may retain diagnostic logs only")
    for key in ("pixel_facts", "comparison", "independent_decode"):
        if result[key] is not None:
            raise common.CodecV2Error(f"{label} typed rejection must set {key} to null")
    rejection = _validate_rejection(
        result["rejection"],
        f"{label}.rejection",
        gate=case["gate"],
        semantic_classes=case["semantic_classes"],
    )
    return case["disposition"] == "rejected" and rejection == case["expected"]["rejection"]


def _validate_unexpected_success(
    *,
    result: dict[str, Any],
    case: dict[str, Any],
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]],
    label: str,
) -> None:
    if result["rejection"] is not None or result["independent_decode"] is not None:
        raise common.CodecV2Error(f"{label} unexpected success cannot contain rejection/decode facts")
    if case["gate"] == "avif-decode":
        if result["observed_outcome"] != "decoded-rgba8":
            raise common.CodecV2Error(f"{label} decode success has the wrong observed outcome")
        by_role = _require_artifact_roles(
            artifacts,
            {"observed-rgba", "observed-alpha"},
            allow_diagnostic_logs=True,
            label=label,
        )
        facts = common.validate_pixel_facts(
            result["pixel_facts"],
            f"{label}.pixel_facts",
            expected_contract="oriented-straight-rgba8-v1",
        )
        rgba, rgba_path = by_role["observed-rgba"]
        alpha, alpha_path = by_role["observed-alpha"]
        common.verify_raw_pixel_facts(
            rgba_path,
            alpha_path,
            _artifact_binding(rgba),
            _artifact_binding(alpha),
            facts,
            label,
            maximum=common.MAX_RESULT_BYTES,
        )
        if result["comparison"] is not None:
            raise common.CodecV2Error(
                f"{label} rejected fixture has no reference comparison to declare"
            )
    else:
        if result["observed_outcome"] != "encoded-container":
            raise common.CodecV2Error(f"{label} encode success has the wrong observed outcome")
        _require_artifact_roles(
            artifacts,
            {"candidate-container"},
            allow_diagnostic_logs=True,
            label=label,
        )
        if result["pixel_facts"] is not None or result["comparison"] is not None:
            raise common.CodecV2Error(
                f"{label} rejected encode success cannot invent independently decoded pixels"
            )


def _validate_independent_decode_failure(
    *,
    result: dict[str, Any],
    invocation: dict[str, Any],
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]],
    candidate_timing: dict[str, Any],
    label: str,
) -> tuple[dict[str, Any], str]:
    if result["observed_outcome"] != "independent-decode-failure":
        raise common.CodecV2Error(f"{label} independent failure has the wrong observed outcome")
    if result["pixel_facts"] is not None or result["comparison"] is not None or result["rejection"] is not None:
        raise common.CodecV2Error(f"{label} independent failure cannot claim decoded output facts")
    by_role = _require_artifact_roles(
        artifacts,
        {"candidate-container"},
        allow_diagnostic_logs=True,
        label=label,
    )
    failure_result = common.exact_object(
        result["independent_decode"],
        INDEPENDENT_FAILURE_FIELDS,
        f"{label}.independent_decode",
    )
    if failure_result["kind"] != "failed":
        raise common.CodecV2Error(f"{label} independent failure variant is not tagged failed")
    container = by_role["candidate-container"][0]
    if failure_result["candidate_container_artifact_id"] != container["artifact_id"]:
        raise common.CodecV2Error(f"{label} independent failure container reference drift")
    configured = invocation["independent_decode"]
    if configured is None:
        raise common.CodecV2Error(f"{label} has no configured independent decoder")
    generator = common.exact_object(
        failure_result["generator"],
        INDEPENDENT_GENERATOR_FIELDS,
        f"{label}.independent_decode.generator",
    )
    expected_generator = {key: configured[key] for key in INDEPENDENT_GENERATOR_FIELDS}
    if generator != expected_generator:
        raise common.CodecV2Error(f"{label} independent failure generator identity drift")
    process = _process_options(
        failure_result["process"],
        f"{label}.independent_decode.process",
        minimum_address_space=1,
    )
    if process != configured["process"]:
        raise common.CodecV2Error(f"{label} independent failure process binding drift")
    timing = common.validate_timing(
        failure_result["timing"],
        f"{label}.independent_decode.timing",
        maximum_ms=MAX_STAGE_DURATION_MILLISECONDS,
    )
    exit_facts = _validate_exit(
        failure_result["exit"], f"{label}.independent_decode.exit"
    )
    if exit_facts["kind"] not in PROCESS_ERROR_EXITS | {"typed-rejection"}:
        raise common.CodecV2Error(f"{label} independent failure has no failing exit")
    _validate_process_timing(
        timing,
        exit_facts,
        timeout=configured["process"]["options"]["timeout_milliseconds"],
        label=f"{label}.independent_decode",
    )
    candidate_finished = common.parse_timestamp(
        candidate_timing["finished_at_utc"],
        f"{label}.candidate_execution.timing.finished_at_utc",
    )
    independent_started = common.parse_timestamp(
        timing["started_at_utc"],
        f"{label}.independent_decode.timing.started_at_utc",
    )
    if independent_started < candidate_finished:
        raise common.CodecV2Error(
            f"{label} independent decode must start after candidate encode finishes"
        )
    expected_status = "failed" if exit_facts["kind"] == "typed-rejection" else "error"
    expected_failure_kind = (
        "independent-decode-rejection"
        if exit_facts["kind"] == "typed-rejection"
        else "independent-decode-error"
    )
    nested_failure = _validate_failure(
        failure_result["failure"],
        f"{label}.independent_decode.failure",
        expected_kind=expected_failure_kind,
        expected_error_code=exit_facts["kind"],
    )
    if result["failure"] != nested_failure:
        raise common.CodecV2Error(f"{label} top-level and independent failure facts differ")
    return timing, expected_status


def _validate_case_result(
    value: Any,
    index: int,
    *,
    context: DescriptorContext,
    root: common.AnchoredRoot,
    paths: dict[str, tuple[str, int]],
) -> tuple[str, str, dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    label = f"case_results[{index}]"
    result = common.exact_object(value, CASE_RESULT_FIELDS, label)
    case_id = common.identifier(result["case_id"], f"{label}.case_id")
    if case_id not in context.cases:
        raise common.CodecV2Error(f"{label} references a case outside the descriptor")
    case = context.cases[case_id]
    invocation = context.invocations[case_id]
    status = result["status"]
    if status not in {"passed", "failed", "error", "not-run"}:
        raise common.CodecV2Error(f"{label}.status is unsupported")
    if result["observed_outcome"] not in {
        "decoded-rgba8",
        "encoded-container",
        "encoded-container-and-independent-rgba8",
        "typed-rejection",
        "independent-decode-failure",
        "runner-error",
        "not-run",
    }:
        raise common.CodecV2Error(f"{label}.observed_outcome is unsupported")
    raw_artifacts = result["artifacts"]
    if not isinstance(raw_artifacts, list) or len(raw_artifacts) > 8:
        raise common.CodecV2Error(f"{label}.artifacts must be a bounded array")
    artifacts: dict[str, tuple[dict[str, Any], common.AnchoredFile]] = {}
    for artifact_index, raw_artifact in enumerate(raw_artifacts):
        artifact, path = _validate_result_artifact(
            raw_artifact, f"{label}.artifacts[{artifact_index}]", root, paths
        )
        artifact_id = artifact["artifact_id"]
        if artifact_id in artifacts:
            raise common.CodecV2Error(f"{label} has duplicate artifact_id {artifact_id!r}")
        artifacts[artifact_id] = (artifact, path)
    if list(artifacts) != sorted(artifacts):
        raise common.CodecV2Error(f"{label}.artifacts must be sorted by artifact_id")

    observed_timings: list[tuple[str, dict[str, Any]]] = []
    candidate_timing = None
    candidate_exit = None
    if status != "not-run":
        candidate_timing, candidate_exit = _validate_candidate_execution(
            result["candidate_execution"],
            f"{label}.candidate_execution",
            invocation=invocation,
        )
        observed_timings.append((f"{label}.candidate_execution.timing", candidate_timing))
    else:
        if result["candidate_execution"] is not None:
            raise common.CodecV2Error(f"{label} not-run case must not contain candidate execution facts")
        _require_only_diagnostic_logs(result, artifacts, label=label)
        if result["observed_outcome"] != "not-run":
            raise common.CodecV2Error(f"{label} not-run status has the wrong observed outcome")
        _validate_failure(
            result["failure"],
            f"{label}.failure",
            expected_kind="not-run",
            expected_error_code="not-run",
        )
        return case_id, status, result, observed_timings

    if candidate_exit is None or candidate_timing is None:
        raise common.CodecV2Error(f"{label} executed case is missing candidate execution facts")
    exit_kind = candidate_exit["kind"]
    if exit_kind in PROCESS_ERROR_EXITS:
        if status != "error" or result["observed_outcome"] != "runner-error":
            raise common.CodecV2Error(f"{label} candidate process failure must remain an error")
        _require_only_diagnostic_logs(result, artifacts, label=label)
        _validate_failure(
            result["failure"],
            f"{label}.failure",
            expected_kind="candidate-process-error",
            expected_error_code=exit_kind,
        )
        return case_id, status, result, observed_timings
    if exit_kind not in {"success", "typed-rejection"}:
        raise common.CodecV2Error(f"{label} executed candidate has an unsupported exit kind")

    if exit_kind == "typed-rejection":
        expectation_satisfied = _validate_typed_rejection_outcome(
            result=result,
            case=case,
            artifacts=artifacts,
            label=label,
        )
        if expectation_satisfied:
            if status != "passed" or result["failure"] is not None or artifacts:
                raise common.CodecV2Error(
                    f"{label} matching typed rejection must be a strict passed result"
                )
        else:
            if status != "failed":
                raise common.CodecV2Error(
                    f"{label} unexpected or mismatched typed rejection must be failed"
                )
            failure_kind = (
                "unexpected-typed-rejection"
                if case["disposition"] == "accepted"
                else "typed-rejection-mismatch"
            )
            _validate_failure(
                result["failure"],
                f"{label}.failure",
                expected_kind=failure_kind,
                expected_error_code=failure_kind,
            )
        return case_id, status, result, observed_timings

    if case["disposition"] == "rejected":
        if status != "failed":
            raise common.CodecV2Error(f"{label} rejected fixture clean success must be failed")
        _validate_unexpected_success(
            result=result,
            case=case,
            artifacts=artifacts,
            label=label,
        )
        _validate_failure(
            result["failure"],
            f"{label}.failure",
            expected_kind="unexpected-success",
            expected_error_code="unexpected-success",
        )
        return case_id, status, result, observed_timings

    independent = result["independent_decode"]
    if isinstance(independent, dict) and independent.get("kind") == "failed":
        if case["gate"] != "avif-encode":
            raise common.CodecV2Error(f"{label} decode case cannot report an independent stage")
        independent_timing, expected_status = _validate_independent_decode_failure(
            result=result,
            invocation=invocation,
            artifacts=artifacts,
            candidate_timing=candidate_timing,
            label=label,
        )
        if status != expected_status:
            raise common.CodecV2Error(f"{label} independent failure has the wrong case status")
        observed_timings.append((f"{label}.independent_decode.timing", independent_timing))
        return case_id, status, result, observed_timings

    if status not in {"passed", "failed"}:
        raise common.CodecV2Error(f"{label} clean accepted output must be passed or failed")
    receipt_timing, expectation_satisfied = _validate_accepted_clean_output(
        case_result=result,
        case=case,
        invocation=invocation,
        artifacts=artifacts,
        context=context,
        candidate_timing=candidate_timing,
        label=label,
        allow_diagnostic_logs=status == "failed",
    )
    if receipt_timing is not None:
        observed_timings.append((f"{label}.independent_decode.receipt.timing", receipt_timing))
    if expectation_satisfied:
        if status != "passed" or result["failure"] is not None:
            raise common.CodecV2Error(
                f"{label} output satisfies the fixture and cannot be labeled failed"
            )
    else:
        if status != "failed":
            raise common.CodecV2Error(f"{label} output misses the fixture and cannot pass")
        failure_kind = (
            "decoded-pixels-mismatch"
            if case["gate"] == "avif-decode"
            else "independent-decoded-pixels-mismatch"
        )
        _validate_failure(
            result["failure"],
            f"{label}.failure",
            expected_kind=failure_kind,
            expected_error_code=failure_kind,
        )
    return case_id, status, result, observed_timings


def decode_attestation(
    data: bytes,
    *,
    context: DescriptorContext,
    result_root: Path | common.AnchoredRoot,
) -> dict[str, Any]:
    attestation = common.exact_object(
        common.decode_json(data, "result attestation v2"), ATTESTATION_FIELDS, "attestation"
    )
    if attestation["schema_version"] != 2 or attestation["attestation_id"] != ATTESTATION_ID:
        raise common.CodecV2Error("result attestation v2 identity/version is unsupported")
    if attestation["self_hash_contract"] != common.CANONICAL_HASH_CONTRACT:
        raise common.CodecV2Error("result attestation hash contract is unsupported")
    if attestation["qualification_only"] is not True or attestation["candidate_promotion_claim"] is not False:
        raise common.CodecV2Error("result attestation v2 must remain qualification-only")
    if attestation["promotion_evidence_eligible"] is not False:
        raise common.CodecV2Error("result attestation v2 cannot be promotion evidence")
    if attestation["independent_implementation_review_complete"] is not False:
        raise common.CodecV2Error("v2 structural independence is review-pending, not human approval")
    if attestation["run_id"] != f"bgdcq2-{context.descriptor_sha256}":
        raise common.CodecV2Error("attestation run_id does not match descriptor")
    descriptor_binding = _hash_size(attestation["run_descriptor"], "attestation.run_descriptor")
    if descriptor_binding != {
        "sha256": context.descriptor_sha256,
        "size_bytes": len(context.descriptor_bytes),
    }:
        raise common.CodecV2Error("attestation descriptor binding mismatch")
    descriptor = context.descriptor
    build_manifest = context.build.manifest
    expected_identity = {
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
        "runtime_sha256": build_manifest["runtime_sha256"],
        "execution_options_sha256": descriptor["execution_options_sha256"],
    }
    resolved = common.exact_object(attestation["resolved_identity"], RESOLVED_FIELDS, "resolved_identity")
    if resolved != expected_identity:
        raise common.CodecV2Error("attestation resolved identity differs from descriptor/build")
    run_timing = common.validate_timing(attestation["timing"], "attestation.timing", maximum_ms=86_400_000)

    root = result_root if isinstance(result_root, common.AnchoredRoot) else common.AnchoredRoot(result_root, "result artifact root")
    if common.is_contained(root.path, context.input_root.path) or common.is_contained(context.input_root.path, root.path):
        raise common.CodecV2Error("result and input roots must be disjoint")
    raw_results = attestation["case_results"]
    if not isinstance(raw_results, list) or not 1 <= len(raw_results) <= common.MAX_CASES:
        raise common.CodecV2Error("case_results must be a bounded nonempty array")
    budget_bindings: list[tuple[Any, str, int]] = []
    for result_index, raw_result in enumerate(raw_results):
        result = common.exact_object(
            raw_result, CASE_RESULT_FIELDS, f"case_results[{result_index}]"
        )
        if not isinstance(result["artifacts"], list) or len(result["artifacts"]) > 8:
            raise common.CodecV2Error(
                f"case_results[{result_index}].artifacts must be a bounded array"
            )
        for artifact_index, raw_artifact in enumerate(result["artifacts"]):
            artifact = common.exact_object(
                raw_artifact,
                ARTIFACT_FIELDS,
                f"case_results[{result_index}].artifacts[{artifact_index}]",
            )
            budget_bindings.append(
                (
                    {key: artifact[key] for key in common.FILE_BINDING_FIELDS},
                    f"case_results[{result_index}].artifacts[{artifact_index}]",
                    common.MAX_RESULT_BYTES,
                )
            )
    common.preflight_binding_budget(
        budget_bindings,
        label="result artifact corpus",
        maximum_unique_files=MAX_RESULT_BOUND_FILES,
        maximum_total_bytes=MAX_RESULT_BOUND_BYTES,
    )
    paths: dict[str, tuple[str, int]] = {}
    case_ids: list[str] = []
    statuses: list[str] = []
    normalized_results: list[dict[str, Any]] = []
    observed_timings: list[tuple[str, dict[str, Any]]] = []
    for index, raw_result in enumerate(raw_results):
        case_id, status, normalized, result_timings = _validate_case_result(
            raw_result, index, context=context, root=root, paths=paths
        )
        case_ids.append(case_id)
        statuses.append(status)
        normalized_results.append(normalized)
        observed_timings.extend(result_timings)
    run_started = common.parse_timestamp(run_timing["started_at_utc"], "attestation.timing.started_at_utc")
    run_finished = common.parse_timestamp(
        run_timing["finished_at_utc"], "attestation.timing.finished_at_utc"
    )
    for timing_label, child_timing in observed_timings:
        child_started = common.parse_timestamp(
            child_timing["started_at_utc"], f"{timing_label}.started_at_utc"
        )
        child_finished = common.parse_timestamp(
            child_timing["finished_at_utc"], f"{timing_label}.finished_at_utc"
        )
        if child_started < run_started or child_finished > run_finished:
            raise common.CodecV2Error(f"{timing_label} is outside the attested run interval")
    required_ids = list(context.cases)
    if case_ids != required_ids:
        raise common.CodecV2Error("case_results must cover descriptor cases in sorted order")
    coverage = common.exact_object(attestation["coverage"], COVERAGE_FIELDS, "coverage")
    expected_coverage = {
        "fixture_status": descriptor["fixtures"]["fixture_status"],
        "required_case_count": len(required_ids),
        "reported_case_count": len(case_ids),
        "all_required_cases_reported": case_ids == required_ids,
        "fixture_definition_complete": descriptor["fixtures"]["fixture_status"] == "definition-complete",
    }
    if coverage != expected_coverage:
        raise common.CodecV2Error("attestation coverage declaration disagrees with descriptor/results")
    if attestation["case_results_sha256"] != case_results_sha256(raw_results):
        raise common.CodecV2Error("case-result index hash mismatch")
    if attestation["result_artifacts_root_contract"] != RESULT_ROOT_CONTRACT:
        raise common.CodecV2Error("result artifact-root contract is unsupported")
    if attestation["result_artifacts_root_sha256"] != result_artifact_root_sha256(raw_results):
        raise common.CodecV2Error("result artifact-root hash mismatch")
    if all(status == "passed" for status in statuses):
        expected_status = "passed"
    elif any(status in {"failed", "error"} for status in statuses):
        expected_status = "failed"
    else:
        expected_status = "incomplete"
    if attestation["run_status"] != expected_status:
        raise common.CodecV2Error("run_status disagrees with case statuses")
    if attestation["attestation_sha256"] != attestation_sha256(attestation):
        raise common.CodecV2Error("result attestation self-hash mismatch")
    return attestation


def load_attestation(
    path: Path,
    *,
    context: DescriptorContext,
    result_root: Path,
) -> dict[str, Any]:
    root = common.AnchoredRoot(result_root, "result artifact root")
    try:
        relative = path.relative_to(root.path).as_posix()
    except ValueError as error:
        raise common.CodecV2Error("result attestation v2 must be inside its result root") from error
    data = root.file(common.relative_path(relative, "result attestation path")).read_verified(
        "result attestation v2", maximum=common.MAX_JSON_BYTES
    )
    return decode_attestation(data, context=context, result_root=root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("descriptor", type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    parser.add_argument("--attestation", type=Path)
    parser.add_argument("--result-root", type=Path)
    arguments = parser.parse_args(argv)
    if (arguments.attestation is None) != (arguments.result_root is None):
        parser.error("--attestation and --result-root must be supplied together")
    try:
        context = load_descriptor(arguments.descriptor, input_root=arguments.input_root)
        if arguments.attestation is None:
            print(
                f"valid {DESCRIPTOR_ID}: cases={len(context.cases)}, execution_observed=false, "
                "promotion_evidence_eligible=false"
            )
        else:
            attestation = load_attestation(
                arguments.attestation,
                context=context,
                result_root=arguments.result_root,
            )
            print(
                f"valid {ATTESTATION_ID}: status={attestation['run_status']}, "
                f"cases={len(attestation['case_results'])}, promotion_evidence_eligible=false, "
                "independent_implementation_review_complete=false"
            )
    except common.CodecV2Error as error:
        print(f"codec run v2 validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
