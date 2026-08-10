from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import jsonschema
except ModuleNotFoundError:  # Optional: authoritative validators use only the stdlib.
    jsonschema = None


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import codec_v2 as common  # noqa: E402
import codec_candidate_contract_v1 as candidate_contract  # noqa: E402
import validate_fixture_manifest_v2 as fixtures  # noqa: E402
import validate_independent_decode_receipt_v2 as receipts  # noqa: E402
import validate_run_v2 as runs  # noqa: E402
import validate_runner_build_manifest_v2 as builds  # noqa: E402


def _write(root: Path, relative: str, data: bytes) -> dict[str, object]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {
        "path": relative,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


def _hash_size(binding: dict[str, object]) -> dict[str, object]:
    return {"sha256": binding["sha256"], "size_bytes": binding["size_bytes"]}


def _pixel_facts(rgba: bytes, *, contract: str) -> dict[str, object]:
    alpha = rgba[3::4]
    transparent = partial = opaque = hidden_nonzero = 0
    hidden = hashlib.sha256()
    for offset in range(0, len(rgba), 4):
        value = rgba[offset + 3]
        if value == 0:
            transparent += 1
            rgb = rgba[offset : offset + 3]
            hidden.update(rgb)
            hidden_nonzero += int(any(rgb))
        elif value == 255:
            opaque += 1
        else:
            partial += 1
    return {
        "pixel_contract": contract,
        "width": 2,
        "height": 2,
        "rgba_sha256": hashlib.sha256(rgba).hexdigest(),
        "alpha_sha256": hashlib.sha256(alpha).hexdigest(),
        "alpha_min": min(alpha),
        "alpha_max": max(alpha),
        "alpha_level_count": len(set(alpha)),
        "transparent_pixel_count": transparent,
        "partial_alpha_pixel_count": partial,
        "opaque_pixel_count": opaque,
        "hidden_rgb_nonzero_transparent_pixel_count": hidden_nonzero,
        "hidden_rgb_sha256": hidden.hexdigest() if transparent else None,
        "orientation_contract": "identity",
        "color_contract": "srgb8-v1",
        "alpha_contract": "straight-unassociated-dirty-v1",
    }


def _timing(start: str = "2026-08-09T12:00:00.000Z", finish: str = "2026-08-09T12:00:01.000Z") -> dict[str, object]:
    return {
        "started_at_utc": start,
        "finished_at_utc": finish,
        "duration_milliseconds": 1000,
    }


def _process_options() -> dict[str, object]:
    options = {
        "environment": [],
        "network_access": "forbidden",
        "system_codec_access": "forbidden",
        "process_isolation": "fresh-process",
        "timeout_milliseconds": 30_000,
        "address_space_limit_bytes": 536_870_912,
        "worker_limit": 1,
    }
    return {
        "options": options,
        "options_sha256": common.canonical_digest(runs.PROCESS_CONTRACT, options),
    }


def _receipt(
    *,
    generator: dict,
    input_artifact: dict,
    input_role: str,
    rgba_artifact_id: str,
    rgba: bytes,
    alpha_artifact_id: str,
    facts: dict,
    timing: dict[str, object] | None = None,
) -> dict:
    invocation = {
        "invocation_sha256": "0" * 64,
        "input_container": {
            "artifact_id": input_artifact["artifact_id"],
            "role": input_role,
            "sha256": input_artifact["sha256"],
            "size_bytes": input_artifact["size_bytes"],
            "media_type": "image/avif",
        },
        **_process_options()["options"],
    }
    invocation_payload = dict(invocation)
    invocation_payload.pop("invocation_sha256")
    invocation["invocation_sha256"] = common.canonical_digest(
        receipts.INVOCATION_CONTRACT, invocation_payload
    )
    receipt = {
        "schema_version": 1,
        "receipt_id": receipts.RECEIPT_ID,
        "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
        "receipt_sha256": "0" * 64,
        "qualification_only": True,
        "promotion_evidence_eligible": False,
        "generator": {
            "generator_id": generator["generator_id"],
            "implementation_family": generator["implementation_family"],
            "immutable_revision": generator["immutable_revision"],
            "source_archive_sha256": generator["source_archive"]["sha256"],
            "protocol_id": generator["protocol_id"],
            "executable": _hash_size(generator["executable"]),
            "recipe": _hash_size(generator["recipe"]),
        },
        "invocation": invocation,
        "result": {
            "outcome": "decoded-rgba8",
            "rgba_artifact_id": rgba_artifact_id,
            "rgba_sha256": hashlib.sha256(rgba).hexdigest(),
            "rgba_size_bytes": len(rgba),
            "alpha_artifact_id": alpha_artifact_id,
            "alpha_sha256": hashlib.sha256(rgba[3::4]).hexdigest(),
            "alpha_size_bytes": len(rgba) // 4,
            "pixel_facts": facts,
            "pixel_facts_sha256": common.canonical_digest(
                receipts.PIXEL_FACTS_CONTRACT, facts
            ),
        },
        "timing": _timing() if timing is None else timing,
        "exit": {"kind": "success", "code": 0, "signal": None, "timed_out": False},
    }
    receipt["receipt_sha256"] = receipts.receipt_sha256(receipt)
    return receipt


class Bundle:
    def __init__(self, base: Path, *, same_candidate_family: bool = False) -> None:
        self.base = base
        self.input_root = base / "inputs"
        self.fixture_root = self.input_root / "fixture-cache"
        self.result_root = base / "results"
        self.input_root.mkdir()
        self.fixture_root.mkdir()
        self.result_root.mkdir()

        self.registry = json.loads((ROOT / "codecs/candidates.json").read_text())
        self.candidate = self.registry["candidates"][0]
        registry_bytes = json.dumps(
            self.registry, sort_keys=True, separators=(",", ":")
        ).encode()
        self.registry_binding = _write(
            self.input_root, "contracts/candidates.json", registry_bytes
        )

        self.source_rgba = bytes(
            [
                7,
                9,
                11,
                0,
                20,
                30,
                40,
                64,
                80,
                90,
                100,
                128,
                200,
                210,
                220,
                255,
            ]
        )
        self.source_facts = _pixel_facts(
            self.source_rgba, contract="source-straight-rgba8-v1"
        )
        self.oriented_facts = _pixel_facts(
            self.source_rgba, contract="oriented-straight-rgba8-v1"
        )

        license_evidence = _write(
            self.fixture_root,
            "legal/approved.json",
            b'{"review":"synthetic test only"}\n',
        )
        self.license = {
            "license_id": "synthetic-license",
            "spdx": "CC0-1.0",
            "distribution": "redistributable",
            "review_status": "approved",
            "reviewer_name": "Synthetic Test Reviewer",
            "review_date": "2026-08-09",
            "evidence": license_evidence,
        }

        def generator(
            generator_id: str,
            role: str,
            family: str,
            independent: bool,
            protocol: str | None,
        ) -> dict:
            return {
                "generator_id": generator_id,
                "role": role,
                "name": f"Synthetic {generator_id}",
                "version": "1.0.0",
                "implementation_family": family,
                "independent_of_candidate": independent,
                "immutable_revision": hashlib.sha256(generator_id.encode()).hexdigest(),
                "source_archive": _write(
                    self.fixture_root,
                    f"generators/{generator_id}.source",
                    f"synthetic source for {generator_id}\n".encode(),
                ),
                "executable": _write(
                    self.fixture_root,
                    f"generators/{generator_id}.bin",
                    f"synthetic executable for {generator_id}\n".encode(),
                ),
                "recipe": _write(
                    self.fixture_root,
                    f"generators/{generator_id}.recipe.json",
                    json.dumps({"protocol": protocol}).encode(),
                ),
                "protocol_id": protocol,
                "license_id": "synthetic-license",
            }

        self.generators = [
            generator(
                "container-generator",
                "input-container-generator",
                "synthetic-container",
                False,
                None,
            ),
            generator(
                "independent-decoder",
                "independent-reference",
                "libavif" if same_candidate_family else "synthetic-reference",
                True,
                "bgd-independent-decoder-stdio-v1",
            ),
            generator(
                "source-generator",
                "input-raster-generator",
                "synthetic-raster",
                False,
                None,
            ),
        ]
        generator_by_id = {item["generator_id"]: item for item in self.generators}
        self.reference_generator = generator_by_id["independent-decoder"]

        def artifact(
            artifact_id: str,
            role: str,
            relative: str,
            data: bytes,
            media_type: str,
            generator_id: str,
        ) -> dict:
            return {
                "artifact_id": artifact_id,
                "role": role,
                **_write(self.fixture_root, relative, data),
                "media_type": media_type,
                "generator_id": generator_id,
                "license_id": "synthetic-license",
            }

        expected_container_bytes = b"synthetic expected avif container\n"
        self.expected_container = artifact(
            "expected-container",
            "expected-container",
            "media/expected.avif",
            expected_container_bytes,
            "image/avif",
            "container-generator",
        )
        expected_rgba = artifact(
            "expected-rgba",
            "expected-rgba",
            "planes/expected.rgba",
            self.source_rgba,
            "application/x-bgd-rgba8",
            "independent-decoder",
        )
        expected_alpha = artifact(
            "expected-alpha",
            "expected-alpha",
            "planes/expected.alpha",
            self.source_rgba[3::4],
            "application/x-bgd-alpha8",
            "independent-decoder",
        )
        fixture_receipt = _receipt(
            generator=self.reference_generator,
            input_artifact=self.expected_container,
            input_role="expected-container",
            rgba_artifact_id="expected-rgba",
            rgba=self.source_rgba,
            alpha_artifact_id="expected-alpha",
            facts=self.oriented_facts,
        )
        expected_receipt = artifact(
            "expected-receipt",
            "independent-decode-receipt",
            "receipts/expected.json",
            common.canonical_bytes(fixture_receipt),
            "application/vnd.bgd.independent-decode-receipt+json",
            "independent-decoder",
        )
        source_rgba = artifact(
            "source-rgba",
            "input-rgba",
            "planes/source.rgba",
            self.source_rgba,
            "application/x-bgd-rgba8",
            "source-generator",
        )
        self.fixture_artifacts = sorted(
            [expected_alpha, self.expected_container, expected_receipt, expected_rgba, source_rgba],
            key=lambda item: item["artifact_id"],
        )

        accepted_request = {
            "contract_id": fixtures.REQUEST_CONTRACT,
            "entrypoint": "candidate-encode",
            "input_artifact_id": "source-rgba",
            "decode": None,
            "encode": {
                "width": 2,
                "height": 2,
                "color_quality": 100,
                "alpha_quality": 100,
                "bit_depth": 8,
                "chroma": "yuv444",
                "range": "full",
                "alpha_mode": "straight-unassociated-dirty",
                "speed": 10,
                "worker_limit": 1,
                "metadata_policy": "strip",
            },
        }
        rejected_request = copy.deepcopy(accepted_request)
        rejected_request["encode"]["color_quality"] = 0
        self.fixture_cases = [
            {
                "case_id": "accepted-encode",
                "gate": "avif-encode",
                "disposition": "accepted",
                "semantic_classes": ["hidden-rgb-alpha-zero", "rgba8-soft-alpha-exact"],
                "input_artifact_id": "source-rgba",
                "execution_request": accepted_request,
                "execution_request_sha256": fixtures.request_sha256(accepted_request),
                "input_pixel_facts": self.source_facts,
                "expected": {
                    "outcome": "encoded-container-and-independent-rgba8",
                    "reference_generator_id": "independent-decoder",
                    "container_artifact_id": "expected-container",
                    "rgba_artifact_id": "expected-rgba",
                    "alpha_artifact_id": "expected-alpha",
                    "independent_decode_receipt_artifact_id": "expected-receipt",
                    "pixel_facts": self.oriented_facts,
                    "comparison": {
                        "mode": "bounded-rgb8-exact-alpha",
                        "dimensions": "exact",
                        "alpha": "exact",
                        "max_rgb_channel_delta": 2,
                        "max_rgb_absolute_error_sum": 64,
                    },
                    "rejection": None,
                },
            },
            {
                "case_id": "rejected-quality",
                "gate": "avif-encode",
                "disposition": "rejected",
                "semantic_classes": ["quality-out-of-range"],
                "input_artifact_id": "source-rgba",
                "execution_request": rejected_request,
                "execution_request_sha256": fixtures.request_sha256(rejected_request),
                "input_pixel_facts": None,
                "expected": {
                    "outcome": "typed-rejection",
                    "reference_generator_id": None,
                    "container_artifact_id": None,
                    "rgba_artifact_id": None,
                    "alpha_artifact_id": None,
                    "independent_decode_receipt_artifact_id": None,
                    "pixel_facts": None,
                    "comparison": None,
                    "rejection": {
                        "error_code": "quality-out-of-range",
                        "stage": "encode-options",
                        "full_decode_started": False,
                        "partial_output_created": False,
                    },
                },
            },
        ]
        self.fixture_manifest = {
            "schema_version": 2,
            "manifest_id": fixtures.MANIFEST_ID,
            "qualification_only": True,
            "media_storage": "external-cache-only",
            "execution_evidence_separate": True,
            "fixture_status": {
                "avif_decode": "incomplete",
                "avif_encode": "incomplete",
                "heif_decode": "blocked-legal",
            },
            "coverage_contract_id": fixtures.COVERAGE_CONTRACT_ID,
            "coverage_contract_sha256": fixtures.coverage_contract_sha256(
                fixtures.IMMUTABLE_COVERAGE
            ),
            "coverage_contract": copy.deepcopy(fixtures.IMMUTABLE_COVERAGE),
            "coverage": {
                "avif-decode": {"case_ids": [], "accepted": [], "rejected": [], "complete": False},
                "avif-encode": {
                    "case_ids": ["accepted-encode", "rejected-quality"],
                    "accepted": ["hidden-rgb-alpha-zero", "rgba8-soft-alpha-exact"],
                    "rejected": ["quality-out-of-range"],
                    "complete": False,
                },
                "heif-decode": {"case_ids": [], "accepted": [], "rejected": [], "complete": False},
            },
            "generators": self.generators,
            "licenses": [self.license],
            "artifacts": self.fixture_artifacts,
            "cases": self.fixture_cases,
        }
        fixture_bytes = common.canonical_bytes(self.fixture_manifest)
        self.fixture_binding = _write(
            self.input_root, "contracts/fixtures-v2.json", fixture_bytes
        )

        self.runner_binding = _write(
            self.input_root, "bin/codec-runner", b"synthetic runner bytes\n"
        )
        contract_sources = [
            {
                "role": role,
                **_write(self.input_root, relative, (ROOT / relative).read_bytes()),
            }
            for role, relative in builds.CONTRACT_SOURCES
        ]
        linked_components = []
        for component in self.candidate["source_components"]:
            linked_components.append(
                {
                    "component_id": component["component_id"],
                    "source_revision": component["immutable_revision"],
                    "source_archive_sha256": component["source_archive"]["sha256"],
                    "artifact": _write(
                        self.input_root,
                        f"native/{component['component_id']}.a",
                        f"synthetic {component['component_id']} archive\n".encode(),
                    ),
                }
            )
        linked_components.sort(key=lambda component: component["component_id"])
        runtime = {
            "contract_id": builds.RUNTIME_CONTRACT,
            "candidate_id": self.candidate["candidate_id"],
            "candidate_record_sha256": self.candidate["record_sha256"],
            "candidate_contract_sha256": candidate_contract.candidate_contract_sha256(
                self.candidate
            ),
            "capabilities": self.candidate["capabilities"],
            "linked_components": linked_components,
        }
        self.build_manifest = {
            "schema_version": 1,
            "manifest_id": builds.MANIFEST_ID,
            "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
            "manifest_sha256": "0" * 64,
            "qualification_only": True,
            "promotion_evidence_eligible": False,
            "application_revision": "0" * 40,
            "target": "x86_64-unknown-linux-gnu",
            "profile": "debug",
            "source_tree": "unknown",
            "build_network": "unknown",
            "runner": self.runner_binding,
            "contract_set_id": builds.CONTRACT_SET_ID,
            "contract_set_sha256": builds.contract_set_sha256(contract_sources),
            "contract_sources": contract_sources,
            "toolchain": {
                "rustc_version": "rustc 1.97.1 synthetic",
                "cargo_version": "cargo 1.97.1 synthetic",
                "compiler_id": "gcc synthetic",
                "compiler_version": "gcc 15 synthetic",
                "linker_id": "ld synthetic",
                "linker_version": "ld 2.44 synthetic",
                "build_command": ["synthetic-test-build"],
                "environment": [],
                "offline": False,
            },
            "runtime": runtime,
            "runtime_sha256": common.canonical_digest(builds.RUNTIME_CONTRACT, runtime),
        }
        self.build_manifest["manifest_sha256"] = builds.manifest_sha256(self.build_manifest)
        self.build_binding = _write(
            self.input_root,
            "build/runner-build-manifest.json",
            common.canonical_bytes(self.build_manifest),
        )

        candidate_identity = {
            "registry": self.registry_binding,
            "registry_id": self.registry["registry_id"],
            "candidate_id": self.candidate["candidate_id"],
            "candidate_record_sha256": self.candidate["record_sha256"],
            "candidate_contract_id": candidate_contract.CANDIDATE_CONTRACT_ID,
            "candidate_contract_sha256": candidate_contract.candidate_contract_sha256(
                self.candidate
            ),
            "format_family": "avif",
        }
        fixture_identity = {
            "manifest": self.fixture_binding,
            "manifest_id": fixtures.MANIFEST_ID,
            "artifact_root_path": "fixture-cache",
            "artifact_root_contract": fixtures.ROOT_CONTRACT,
            "artifact_root_sha256": fixtures.artifact_root_sha256(self.fixture_manifest),
            "lane": "avif-encode",
            "fixture_status": "incomplete",
            "required_case_ids": ["accepted-encode", "rejected-quality"],
        }
        independent_payload = runs._structural_independence_payload(
            candidate_identity=candidate_identity,
            runtime_sha256=self.build_manifest["runtime_sha256"],
            generator=self.reference_generator,
        )
        independent = {
            "generator_id": self.reference_generator["generator_id"],
            "implementation_family": self.reference_generator["implementation_family"],
            "immutable_revision": self.reference_generator["immutable_revision"],
            "source_archive_sha256": self.reference_generator["source_archive"]["sha256"],
            "protocol_id": self.reference_generator["protocol_id"],
            "executable": self.reference_generator["executable"],
            "recipe": self.reference_generator["recipe"],
            "process": _process_options(),
            "structural_independence_relation": "structurally-disjoint-review-pending",
            "structural_independence_sha256": common.canonical_digest(
                runs.INDEPENDENCE_CONTRACT, independent_payload
            ),
        }
        invocations = [
            {
                "case_id": "accepted-encode",
                "execution_request_sha256": self.fixture_cases[0]["execution_request_sha256"],
                "candidate_process": _process_options(),
                "independent_decode": independent,
            },
            {
                "case_id": "rejected-quality",
                "execution_request_sha256": self.fixture_cases[1]["execution_request_sha256"],
                "candidate_process": _process_options(),
                "independent_decode": None,
            },
        ]
        options = {
            "contract_id": runs.OPTIONS_CONTRACT,
            "network_access": "forbidden",
            "system_codec_access": "forbidden",
            "process_isolation": "fresh-process-per-stage-per-case",
            "case_invocations": invocations,
        }
        self.descriptor = {
            "schema_version": 2,
            "descriptor_id": runs.DESCRIPTOR_ID,
            "canonical_hash_contract": common.CANONICAL_HASH_CONTRACT,
            "qualification_only": True,
            "run_mode": "diagnostic",
            "candidate": candidate_identity,
            "fixtures": fixture_identity,
            "producer": {
                "application_revision": "0" * 40,
                "runner": self.runner_binding,
                "runner_build_manifest": self.build_binding,
                "target": "x86_64-unknown-linux-gnu",
                "profile": "debug",
            },
            "execution_options": options,
            "execution_options_sha256": common.canonical_digest(
                runs.OPTIONS_CONTRACT, options
            ),
        }
        self.descriptor_bytes = common.canonical_bytes(self.descriptor)
        self.descriptor_binding = _write(
            self.input_root, "run/run-descriptor.json", self.descriptor_bytes
        )

    def context(self) -> runs.DescriptorContext:
        return runs.decode_descriptor(self.descriptor_bytes, input_root=self.input_root)

    def attestation(self, context: runs.DescriptorContext) -> dict:
        candidate_container_bytes = b"synthetic candidate avif container A\n"
        candidate_container = {
            "artifact_id": "accepted-container",
            "role": "candidate-container",
            **_write(
                self.result_root,
                "accepted-encode/candidate.avif",
                candidate_container_bytes,
            ),
            "media_type": "image/avif",
        }
        observed_rgba = {
            "artifact_id": "accepted-rgba",
            "role": "observed-rgba",
            **_write(
                self.result_root,
                "accepted-encode/observed.rgba",
                self.source_rgba,
            ),
            "media_type": "application/x-bgd-rgba8",
        }
        observed_alpha = {
            "artifact_id": "accepted-alpha",
            "role": "observed-alpha",
            **_write(
                self.result_root,
                "accepted-encode/observed.alpha",
                self.source_rgba[3::4],
            ),
            "media_type": "application/x-bgd-alpha8",
        }
        result_receipt = _receipt(
            generator=self.reference_generator,
            input_artifact=candidate_container,
            input_role="candidate-container",
            rgba_artifact_id="accepted-rgba",
            rgba=self.source_rgba,
            alpha_artifact_id="accepted-alpha",
            facts=self.oriented_facts,
            timing=_timing(
                "2026-08-09T12:00:01.000Z",
                "2026-08-09T12:00:02.000Z",
            ),
        )
        receipt_artifact = {
            "artifact_id": "accepted-receipt",
            "role": "independent-decode-receipt",
            **_write(
                self.result_root,
                "accepted-encode/receipt.json",
                common.canonical_bytes(result_receipt),
            ),
            "media_type": "application/vnd.bgd.independent-decode-receipt+json",
        }
        accepted = {
            "case_id": "accepted-encode",
            "status": "passed",
            "observed_outcome": "encoded-container-and-independent-rgba8",
            "artifacts": sorted(
                [candidate_container, observed_rgba, observed_alpha, receipt_artifact],
                key=lambda item: item["artifact_id"],
            ),
            "pixel_facts": self.oriented_facts,
            "comparison": {
                "dimensions_exact": True,
                "alpha_exact": True,
                "hidden_rgb_exact": True,
                "max_rgb_channel_delta": 0,
                "rgb_absolute_error_sum": 0,
            },
            "rejection": None,
            "failure": None,
            "candidate_execution": {
                "execution_request_sha256": self.fixture_cases[0]["execution_request_sha256"],
                "process_options_sha256": _process_options()["options_sha256"],
                "timing": _timing(),
                "exit": {"kind": "success", "code": 0, "signal": None, "timed_out": False},
            },
            "independent_decode": {
                "kind": "succeeded",
                "receipt_artifact_id": "accepted-receipt",
                "candidate_container_artifact_id": "accepted-container",
                "decoded_rgba_artifact_id": "accepted-rgba",
                "decoded_alpha_artifact_id": "accepted-alpha",
            },
        }
        rejected = {
            "case_id": "rejected-quality",
            "status": "passed",
            "observed_outcome": "typed-rejection",
            "artifacts": [],
            "pixel_facts": None,
            "comparison": None,
            "rejection": copy.deepcopy(self.fixture_cases[1]["expected"]["rejection"]),
            "failure": None,
            "candidate_execution": {
                "execution_request_sha256": self.fixture_cases[1]["execution_request_sha256"],
                "process_options_sha256": _process_options()["options_sha256"],
                "timing": _timing(),
                "exit": {
                    "kind": "typed-rejection",
                    "code": 0,
                    "signal": None,
                    "timed_out": False,
                },
            },
            "independent_decode": None,
        }
        case_results = [accepted, rejected]
        descriptor = context.descriptor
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
                "finished_at_utc": "2026-08-09T12:00:02.000Z",
                "duration_milliseconds": 2000,
            },
            "coverage": {
                "fixture_status": "incomplete",
                "required_case_count": 2,
                "reported_case_count": 2,
                "all_required_cases_reported": True,
                "fixture_definition_complete": False,
            },
            "case_results_sha256": runs.case_results_sha256(case_results),
            "result_artifacts_root_contract": runs.RESULT_ROOT_CONTRACT,
            "result_artifacts_root_sha256": runs.result_artifact_root_sha256(case_results),
            "run_status": "passed",
            "promotion_evidence_eligible": False,
            "independent_implementation_review_complete": False,
            "case_results": case_results,
        }
        attestation["attestation_sha256"] = runs.attestation_sha256(attestation)
        return attestation


def _rehash_attestation(attestation: dict) -> None:
    attestation["case_results_sha256"] = runs.case_results_sha256(
        attestation["case_results"]
    )
    attestation["result_artifacts_root_sha256"] = runs.result_artifact_root_sha256(
        attestation["case_results"]
    )
    attestation["attestation_sha256"] = runs.attestation_sha256(attestation)


class CodecRunV2Tests(unittest.TestCase):
    @unittest.skipIf(jsonschema is None, "optional jsonschema package is unavailable")
    def test_v2_schemas_accept_the_synthetic_contract_bundle(self) -> None:
        schema_paths = {
            "fixture": ROOT / "codecs/fixtures/v2/manifest.schema.json",
            "descriptor": ROOT / "codecs/qualification/v2/run-descriptor.schema.json",
            "attestation": ROOT
            / "codecs/qualification/v2/result-attestation.schema.json",
            "receipt": ROOT
            / "codecs/qualification/v2/independent-decode-receipt.schema.json",
            "build": ROOT
            / "codecs/qualification/v2/runner-build-manifest.schema.json",
        }
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            receipt_artifact = next(
                artifact
                for artifact in bundle.fixture_artifacts
                if artifact["artifact_id"] == "expected-receipt"
            )
            instances = {
                "fixture": bundle.fixture_manifest,
                "descriptor": bundle.descriptor,
                "attestation": attestation,
                "receipt": json.loads(
                    (bundle.fixture_root / receipt_artifact["path"]).read_text()
                ),
                "build": bundle.build_manifest,
            }
            for name, schema_path in schema_paths.items():
                with self.subTest(schema=name):
                    schema = json.loads(schema_path.read_text())
                    validator_class = jsonschema.validators.validator_for(schema)
                    validator_class.check_schema(schema)
                    validator_class(schema).validate(instances[name])

    @unittest.skipIf(jsonschema is None, "optional jsonschema package is unavailable")
    def test_fixture_schema_matches_authoritative_status_version_and_path_rules(self) -> None:
        schema = json.loads(
            (ROOT / "codecs/fixtures/v2/manifest.schema.json").read_text()
        )
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        validator = validator_class(schema)
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            invalid_values = []

            blocked_avif = copy.deepcopy(bundle.fixture_manifest)
            blocked_avif["fixture_status"]["avif_decode"] = "blocked-legal"
            invalid_values.append(blocked_avif)

            unblocked_heif = copy.deepcopy(bundle.fixture_manifest)
            unblocked_heif["fixture_status"]["heif_decode"] = "incomplete"
            invalid_values.append(unblocked_heif)

            premature_complete = copy.deepcopy(bundle.fixture_manifest)
            premature_complete["fixture_status"]["avif_encode"] = (
                "definition-complete"
            )
            premature_complete["coverage"]["avif-encode"]["complete"] = True
            invalid_values.append(premature_complete)

            leading_zero = copy.deepcopy(bundle.fixture_manifest)
            leading_zero["generators"][0]["version"] = "01.0.0"
            invalid_values.append(leading_zero)

            numeric_prerelease_zero = copy.deepcopy(bundle.fixture_manifest)
            numeric_prerelease_zero["generators"][0]["version"] = "1.0.0-alpha.01"
            invalid_values.append(numeric_prerelease_zero)

            empty_path_component = copy.deepcopy(bundle.fixture_manifest)
            empty_path_component["artifacts"][0]["path"] = "media//invalid.avif"
            invalid_values.append(empty_path_component)

            for index, value in enumerate(invalid_values):
                with self.subTest(index=index):
                    self.assertTrue(list(validator.iter_errors(value)))

    def test_fixture_v2_cannot_claim_definition_complete_before_semantic_attestations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            bundle.fixture_manifest["fixture_status"]["avif_encode"] = (
                "definition-complete"
            )
            bundle.fixture_manifest["coverage"]["avif-encode"]["complete"] = True
            with self.assertRaisesRegex(
                common.CodecV2Error, "semantic-fixture-attestation-contract-pending"
            ):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

    def test_runner_contract_sources_must_match_the_executing_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            source = bundle.build_manifest["contract_sources"][0]
            source_path = bundle.input_root / source["path"]
            changed = source_path.read_bytes() + b"# caller-controlled drift\n"
            source_path.write_bytes(changed)
            source["sha256"] = hashlib.sha256(changed).hexdigest()
            source["size_bytes"] = len(changed)
            bundle.build_manifest["contract_set_sha256"] = builds.contract_set_sha256(
                bundle.build_manifest["contract_sources"]
            )
            bundle.build_manifest["manifest_sha256"] = builds.manifest_sha256(
                bundle.build_manifest
            )
            with self.assertRaisesRegex(
                common.CodecV2Error, "differs from the executing checkout"
            ):
                builds.decode_manifest(
                    common.canonical_bytes(bundle.build_manifest),
                    input_root=common.AnchoredRoot(
                        bundle.input_root, "runner build test root"
                    ),
                )

    def test_runner_contract_sources_require_every_canonical_dependency(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            bundle.build_manifest["contract_sources"].pop(1)
            bundle.build_manifest["contract_set_sha256"] = builds.contract_set_sha256(
                bundle.build_manifest["contract_sources"]
            )
            bundle.build_manifest["manifest_sha256"] = builds.manifest_sha256(
                bundle.build_manifest
            )
            with self.assertRaisesRegex(common.CodecV2Error, "exact required contract set"):
                builds.decode_manifest(
                    common.canonical_bytes(bundle.build_manifest),
                    input_root=common.AnchoredRoot(
                        bundle.input_root, "runner build test root"
                    ),
                )

    def test_runner_contract_source_paths_are_canonical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            source = bundle.build_manifest["contract_sources"][0]
            copied = _write(
                bundle.input_root,
                "contract-sources/renamed-codec-v2.py",
                (bundle.input_root / source["path"]).read_bytes(),
            )
            source.update(copied)
            bundle.build_manifest["contract_set_sha256"] = builds.contract_set_sha256(
                bundle.build_manifest["contract_sources"]
            )
            bundle.build_manifest["manifest_sha256"] = builds.manifest_sha256(
                bundle.build_manifest
            )
            with self.assertRaisesRegex(common.CodecV2Error, "canonical role/path mapping"):
                builds.decode_manifest(
                    common.canonical_bytes(bundle.build_manifest),
                    input_root=common.AnchoredRoot(
                        bundle.input_root, "runner build test root"
                    ),
                )

    def test_runner_build_rejects_aggregate_size_before_opening_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            bundle.build_manifest["runner"] = {
                "path": "missing/oversized-runner",
                "sha256": "a" * 64,
                "size_bytes": common.MAX_FILE_BYTES,
            }
            for index, component in enumerate(
                bundle.build_manifest["runtime"]["linked_components"]
            ):
                component["artifact"] = {
                    "path": f"missing/component-{index}.a",
                    "sha256": f"{index + 1:064x}",
                    "size_bytes": common.MAX_FILE_BYTES,
                }
            runtime = bundle.build_manifest["runtime"]
            bundle.build_manifest["runtime_sha256"] = common.canonical_digest(
                builds.RUNTIME_CONTRACT, runtime
            )
            bundle.build_manifest["manifest_sha256"] = builds.manifest_sha256(
                bundle.build_manifest
            )
            with mock.patch.object(
                common,
                "validate_file_binding",
                side_effect=AssertionError("preflight must reject before artifact reads"),
            ), self.assertRaisesRegex(common.CodecV2Error, "aggregate byte limit"):
                builds.decode_manifest(
                    common.canonical_bytes(bundle.build_manifest),
                    input_root=common.AnchoredRoot(
                        bundle.input_root, "runner build test root"
                    ),
                )

    def test_bound_json_is_verified_and_consumed_from_one_handle(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root_path = Path(directory)
            binding = _write(root_path, "bound.json", b'{"value":"stable"}\n')
            root = common.AnchoredRoot(
                root_path, "single handle root", repository_disjoint=False
            )
            with mock.patch.object(
                root,
                "_open_descriptor",
                wraps=root._open_descriptor,
            ) as opened:
                _, _, data = common.read_bound_bytes(
                    binding,
                    "bound JSON",
                    root,
                    {},
                    maximum=common.MAX_JSON_BYTES,
                )
            self.assertEqual(data, b'{"value":"stable"}\n')
            self.assertEqual(opened.call_count, 1)

    def test_real_v1_registry_evidence_shape_never_reaches_legacy_reader(self) -> None:
        evidence = {
            "evidence_id": "must-not-open",
            "kind": "license-review",
            "path": "legacy/should-never-open.json",
            "sha256": "a" * 64,
            "size_bytes": 123,
        }
        self.assertTrue(runs._registry_has_bound_evidence(evidence))
        nested_registry_fragment: object = []
        for _ in range(5000):
            nested_registry_fragment = [nested_registry_fragment]
        self.assertFalse(runs._registry_has_bound_evidence(nested_registry_fragment))
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            bundle.registry["candidates"][0]["legal_reviews"]["code_license"][
                "evidence"
            ].append(evidence)
            registry_bytes = common.canonical_bytes(bundle.registry)
            registry_path = bundle.input_root / bundle.registry_binding["path"]
            registry_path.write_bytes(registry_bytes)
            bundle.descriptor["candidate"]["registry"]["sha256"] = hashlib.sha256(
                registry_bytes
            ).hexdigest()
            bundle.descriptor["candidate"]["registry"]["size_bytes"] = len(
                registry_bytes
            )
            with self.assertRaisesRegex(
                common.CodecV2Error,
                "without bound evidence files",
            ):
                runs.decode_descriptor(
                    common.canonical_bytes(bundle.descriptor),
                    input_root=bundle.input_root,
                )

    def test_synthetic_encode_bundle_cross_binds_container_receipt_and_planes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            loaded = runs.decode_attestation(
                common.canonical_bytes(attestation),
                context=context,
                result_root=bundle.result_root,
            )
            self.assertEqual(loaded["run_status"], "passed")
            self.assertFalse(loaded["promotion_evidence_eligible"])
            self.assertFalse(loaded["independent_implementation_review_complete"])

    def test_accepted_decode_fixture_receipt_consumes_exact_input_container(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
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
            decode_receipt = _receipt(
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
                    common.canonical_bytes(decode_receipt),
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
            decode_case = {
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
            manifest["cases"] = [decode_case]
            manifest["coverage"] = {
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
            fixtures.decode_manifest(
                common.canonical_bytes(manifest), artifact_root=bundle.fixture_root
            )

            drifted_receipt = copy.deepcopy(decode_receipt)
            drifted_receipt["result"]["pixel_facts"]["orientation_contract"] = (
                "different-orientation"
            )
            drifted_receipt["result"]["pixel_facts_sha256"] = common.canonical_digest(
                receipts.PIXEL_FACTS_CONTRACT,
                drifted_receipt["result"]["pixel_facts"],
            )
            drifted_receipt["receipt_sha256"] = receipts.receipt_sha256(
                drifted_receipt
            )
            drifted_bytes = common.canonical_bytes(drifted_receipt)
            (bundle.fixture_root / receipt_artifact["path"]).write_bytes(drifted_bytes)
            receipt_artifact["sha256"] = hashlib.sha256(drifted_bytes).hexdigest()
            receipt_artifact["size_bytes"] = len(drifted_bytes)
            with self.assertRaisesRegex(common.CodecV2Error, "pixel-facts identity drift"):
                fixtures.decode_manifest(
                    common.canonical_bytes(manifest), artifact_root=bundle.fixture_root
                )

            original_receipt_bytes = common.canonical_bytes(decode_receipt)
            (bundle.fixture_root / receipt_artifact["path"]).write_bytes(
                original_receipt_bytes
            )
            receipt_artifact["sha256"] = hashlib.sha256(
                original_receipt_bytes
            ).hexdigest()
            receipt_artifact["size_bytes"] = len(original_receipt_bytes)
            manifest["cases"][0]["expected"][
                "independent_decode_receipt_artifact_id"
            ] = "expected-receipt"
            with self.assertRaisesRegex(common.CodecV2Error, "exact expected container"):
                fixtures.decode_manifest(
                    common.canonical_bytes(manifest), artifact_root=bundle.fixture_root
                )

    def test_container_b_cannot_reuse_receipt_for_container_a(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            container = next(
                item
                for item in attestation["case_results"][0]["artifacts"]
                if item["role"] == "candidate-container"
            )
            changed = b"synthetic candidate avif container B\n"
            (bundle.result_root / container["path"]).write_bytes(changed)
            container["sha256"] = hashlib.sha256(changed).hexdigest()
            container["size_bytes"] = len(changed)
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "exact candidate-container"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation),
                    context=context,
                    result_root=bundle.result_root,
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            receipt_artifact = next(
                artifact
                for artifact in attestation["case_results"][0]["artifacts"]
                if artifact["role"] == "independent-decode-receipt"
            )
            receipt_path = bundle.result_root / receipt_artifact["path"]
            receipt = json.loads(receipt_path.read_text())
            receipt["timing"] = _timing()
            receipt["receipt_sha256"] = receipts.receipt_sha256(receipt)
            receipt_bytes = common.canonical_bytes(receipt)
            receipt_path.write_bytes(receipt_bytes)
            receipt_artifact["sha256"] = hashlib.sha256(receipt_bytes).hexdigest()
            receipt_artifact["size_bytes"] = len(receipt_bytes)
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(
                common.CodecV2Error,
                "must start after candidate encode finishes",
            ):
                runs.decode_attestation(
                    common.canonical_bytes(attestation),
                    context=context,
                    result_root=bundle.result_root,
                )

    def test_encode_fixture_receipt_pixel_facts_cannot_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            artifact = next(
                item
                for item in bundle.fixture_manifest["artifacts"]
                if item["artifact_id"] == "expected-receipt"
            )
            receipt_path = bundle.fixture_root / artifact["path"]
            receipt = json.loads(receipt_path.read_text())
            receipt["result"]["pixel_facts"]["orientation_contract"] = (
                "different-orientation"
            )
            receipt["result"]["pixel_facts_sha256"] = common.canonical_digest(
                receipts.PIXEL_FACTS_CONTRACT,
                receipt["result"]["pixel_facts"],
            )
            receipt["receipt_sha256"] = receipts.receipt_sha256(receipt)
            receipt_bytes = common.canonical_bytes(receipt)
            receipt_path.write_bytes(receipt_bytes)
            artifact["sha256"] = hashlib.sha256(receipt_bytes).hexdigest()
            artifact["size_bytes"] = len(receipt_bytes)
            with self.assertRaisesRegex(common.CodecV2Error, "pixel-facts identity drift"):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

    def test_unrelated_or_copied_planes_without_matching_receipt_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            rgba = next(
                item
                for item in attestation["case_results"][0]["artifacts"]
                if item["role"] == "observed-rgba"
            )
            changed = bytearray(bundle.source_rgba)
            changed[0] ^= 1
            changed = bytes(changed)
            (bundle.result_root / rgba["path"]).write_bytes(changed)
            rgba["sha256"] = hashlib.sha256(changed).hexdigest()
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "RGBA hash disagrees|receipt does not produce"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation),
                    context=context,
                    result_root=bundle.result_root,
                )

    def test_same_candidate_family_cannot_pose_as_independent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory), same_candidate_family=True)
            with self.assertRaisesRegex(common.CodecV2Error, "not structurally disjoint"):
                bundle.context()

    def test_generator_recipe_protocol_and_invocation_drift_fail(self) -> None:
        mutations = (
            ("implementation_family", "different-family", "implementation_family drift"),
            ("protocol_id", "different-protocol", "protocol_id drift"),
        )
        for field, value, message in mutations:
            with self.subTest(field=field):
                with tempfile.TemporaryDirectory() as directory:
                    bundle = Bundle(Path(directory))
                    independent = bundle.descriptor["execution_options"]["case_invocations"][0]["independent_decode"]
                    independent[field] = value
                    options = bundle.descriptor["execution_options"]
                    bundle.descriptor["execution_options_sha256"] = common.canonical_digest(
                        runs.OPTIONS_CONTRACT, options
                    )
                    with self.assertRaisesRegex(common.CodecV2Error, message):
                        runs.decode_descriptor(
                            common.canonical_bytes(bundle.descriptor),
                            input_root=bundle.input_root,
                        )

        for binding_name in ("executable", "recipe"):
            with self.subTest(binding=binding_name):
                with tempfile.TemporaryDirectory() as directory:
                    bundle = Bundle(Path(directory))
                    independent = bundle.descriptor["execution_options"][
                        "case_invocations"
                    ][0]["independent_decode"]
                    independent[binding_name] = dict(independent[binding_name])
                    independent[binding_name]["sha256"] = "f" * 64
                    options = bundle.descriptor["execution_options"]
                    bundle.descriptor["execution_options_sha256"] = (
                        common.canonical_digest(runs.OPTIONS_CONTRACT, options)
                    )
                    with self.assertRaisesRegex(
                        common.CodecV2Error, "executable/recipe drift"
                    ):
                        runs.decode_descriptor(
                            common.canonical_bytes(bundle.descriptor),
                            input_root=bundle.input_root,
                        )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            process = bundle.descriptor["execution_options"]["case_invocations"][0]["independent_decode"]["process"]
            process["options"]["timeout_milliseconds"] += 1
            options = bundle.descriptor["execution_options"]
            bundle.descriptor["execution_options_sha256"] = common.canonical_digest(
                runs.OPTIONS_CONTRACT, options
            )
            with self.assertRaisesRegex(common.CodecV2Error, "process-options hash mismatch"):
                runs.decode_descriptor(
                    common.canonical_bytes(bundle.descriptor), input_root=bundle.input_root
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            receipt_artifact = next(
                artifact
                for artifact in bundle.fixture_artifacts
                if artifact["artifact_id"] == "expected-receipt"
            )
            receipt = json.loads(
                (bundle.fixture_root / receipt_artifact["path"]).read_text()
            )
            receipt["invocation"]["timeout_milliseconds"] += 1
            receipt["receipt_sha256"] = receipts.receipt_sha256(receipt)
            with self.assertRaisesRegex(common.CodecV2Error, "invocation hash mismatch"):
                receipts.decode_receipt(common.canonical_bytes(receipt))

    def test_fixture_order_duplicates_and_source_archive_tamper_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            bundle.fixture_manifest["artifacts"].reverse()
            with self.assertRaisesRegex(common.CodecV2Error, "sorted by artifact_id"):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            bundle.fixture_manifest["artifacts"].append(
                copy.deepcopy(bundle.fixture_manifest["artifacts"][-1])
            )
            with self.assertRaisesRegex(common.CodecV2Error, "duplicate artifact_id"):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            source_archive = bundle.fixture_manifest["generators"][0]["source_archive"]
            (bundle.fixture_root / source_archive["path"]).write_bytes(
                b"tampered generator source archive\n"
            )
            with self.assertRaisesRegex(common.CodecV2Error, "hash mismatch|size mismatch"):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

    def test_rejected_encode_options_must_actually_be_unsupported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            rejected = bundle.fixture_manifest["cases"][1]
            rejected["execution_request"] = copy.deepcopy(
                bundle.fixture_manifest["cases"][0]["execution_request"]
            )
            rejected["execution_request_sha256"] = fixtures.request_sha256(
                rejected["execution_request"]
            )
            with self.assertRaisesRegex(common.CodecV2Error, "fully supported request"):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

    def test_quality_100_lossy_cannot_claim_exact_rgb(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            accepted = bundle.fixture_manifest["cases"][0]
            accepted["semantic_classes"].append("quality-100-lossy")
            accepted["semantic_classes"].sort()
            accepted["expected"]["comparison"] = {
                "mode": "exact-rgba8",
                "dimensions": "exact",
                "alpha": "exact",
                "max_rgb_channel_delta": 0,
                "max_rgb_absolute_error_sum": 0,
            }
            bundle.fixture_manifest["coverage"]["avif-encode"]["accepted"].append(
                "quality-100-lossy"
            )
            bundle.fixture_manifest["coverage"]["avif-encode"]["accepted"].sort()
            with self.assertRaisesRegex(common.CodecV2Error, "bounded RGB comparison"):
                fixtures.decode_manifest(
                    common.canonical_bytes(bundle.fixture_manifest),
                    artifact_root=bundle.fixture_root,
                )

    def test_rejection_stage_must_match_the_typed_entrypoint(self) -> None:
        rejection = {
            "error_code": "wrong-stage",
            "stage": "encode",
            "full_decode_started": False,
            "partial_output_created": False,
        }
        with self.assertRaisesRegex(common.CodecV2Error, "disagrees with the case entrypoint"):
            fixtures._validate_rejection(rejection, "decode rejection", "avif-decode")
        rejection["stage"] = "decode"
        with self.assertRaisesRegex(common.CodecV2Error, "disagrees with the case entrypoint"):
            fixtures._validate_rejection(rejection, "encode rejection", "avif-encode")

    def test_duplicate_float_unknown_and_unsafe_values_fail(self) -> None:
        with self.assertRaisesRegex(common.CodecV2Error, "duplicate JSON key"):
            runs.decode_descriptor(
                b'{"schema_version":2,"schema_version":2}', input_root=ROOT
            )
        with self.assertRaisesRegex(common.CodecV2Error, "Unicode surrogate"):
            common.decode_json(b'{"value":"\\ud800"}', "surrogate document")
        with self.assertRaisesRegex(common.CodecV2Error, "Unicode surrogate"):
            common.canonical_bytes({"value": "\ud800"})
        with self.assertRaisesRegex(common.CodecV2Error, "cannot parse huge integer"):
            common.decode_json(
                b'{"value":' + b"1" * 5000 + b"}",
                "huge integer",
            )
        with self.assertRaisesRegex(common.CodecV2Error, "at most 128"):
            common.identifier("a" * 129, "oversized identifier")
        with self.assertRaisesRegex(common.CodecV2Error, "floating-point"):
            common.canonical_bytes({"value": 1.5})
        shared = {"stable": [1, 2, 3]}
        self.assertEqual(
            common.canonical_bytes({"left": shared, "right": shared}),
            common.canonical_bytes(
                {"left": copy.deepcopy(shared), "right": copy.deepcopy(shared)}
            ),
        )
        cyclic: list[object] = []
        cyclic.append(cyclic)
        with self.assertRaisesRegex(common.CodecV2Error, "cyclic container"):
            common.canonical_bytes(cyclic)
        deeply_nested = b"[" * 1200 + b"0" + b"]" * 1200
        with self.assertRaisesRegex(common.CodecV2Error, "nesting|too deep"):
            common.decode_json(deeply_nested, "deep document")
        programmatic: object = 0
        for _ in range(common.MAX_JSON_DEPTH + 1):
            programmatic = [programmatic]
        with self.assertRaisesRegex(common.CodecV2Error, "nesting-depth"):
            common.canonical_bytes(programmatic)
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            raw = common.canonical_bytes(bundle.descriptor).replace(
                b'"schema_version":2', b'"schema_version":2.0', 1
            )
            with self.assertRaisesRegex(common.CodecV2Error, "floating-point"):
                runs.decode_descriptor(raw, input_root=bundle.input_root)
            unknown = copy.deepcopy(bundle.descriptor)
            unknown["unexpected"] = True
            with self.assertRaisesRegex(common.CodecV2Error, "unexpected"):
                runs.decode_descriptor(
                    common.canonical_bytes(unknown), input_root=bundle.input_root
                )
            unsafe = copy.deepcopy(bundle.descriptor)
            unsafe["candidate"]["registry"]["path"] = "../candidates.json"
            with self.assertRaisesRegex(common.CodecV2Error, "unsafe path component"):
                runs.decode_descriptor(
                    common.canonical_bytes(unsafe), input_root=bundle.input_root
                )

    def test_artifact_order_timing_coverage_and_cross_binding_tampering_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            attestation["case_results"][0]["artifacts"].reverse()
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "sorted by artifact_id"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation), context=context, result_root=bundle.result_root
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            attestation["timing"]["duration_milliseconds"] = 1999
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "disagrees with timestamps"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation), context=context, result_root=bundle.result_root
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            attestation["case_results"][0]["candidate_execution"]["timing"] = _timing(
                "2026-08-09T11:59:58.000Z",
                "2026-08-09T11:59:59.000Z",
            )
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "outside the attested run interval"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation),
                    context=context,
                    result_root=bundle.result_root,
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            attestation["coverage"]["fixture_definition_complete"] = True
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "coverage declaration"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation),
                    context=context,
                    result_root=bundle.result_root,
                )

        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            context = bundle.context()
            attestation = bundle.attestation(context)
            bridge = attestation["case_results"][0]["independent_decode"]
            bridge["decoded_rgba_artifact_id"] = "accepted-alpha"
            _rehash_attestation(attestation)
            with self.assertRaisesRegex(common.CodecV2Error, "artifact references drift"):
                runs.decode_attestation(
                    common.canonical_bytes(attestation),
                    context=context,
                    result_root=bundle.result_root,
                )

    def test_long_duration_uses_exact_integer_milliseconds(self) -> None:
        timing = {
            "started_at_utc": "2000-01-01T00:00:00.001Z",
            "finished_at_utc": "2026-08-09T12:34:56.789Z",
            "duration_milliseconds": 839_594_096_788,
        }
        self.assertEqual(
            common.validate_timing(
                timing,
                "long timing",
                maximum_ms=900_000_000_000,
            ),
            timing,
        )

    def test_root_and_parent_replacement_during_anchor_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root_path = parent / "root"
            root_path.mkdir()
            (parent / "secret").write_bytes(b"outside anchor\n")
            root = common.AnchoredRoot(
                root_path, "traversal root", repository_disjoint=False
            )
            for unsafe in ("../secret", "./inside", ".", "", "/etc/passwd"):
                with self.subTest(unsafe=unsafe):
                    with self.assertRaises(common.CodecV2Error):
                        root.file(unsafe).read_verified(
                            "unsafe anchored read",
                            maximum=common.MAX_JSON_BYTES,
                        )

        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(common.sys, "platform", "darwin"):
                with self.assertRaisesRegex(common.CodecV2Error, "only on Linux"):
                    common.AnchoredRoot(
                        Path(directory),
                        "unsupported validator host",
                        repository_disjoint=False,
                    )

        real_lstat = os.lstat
        for replace_parent in (False, True):
            with self.subTest(replace_parent=replace_parent):
                with tempfile.TemporaryDirectory() as directory:
                    base = Path(directory)
                    parent = base / "parent"
                    root = parent / "root"
                    parent.mkdir()
                    root.mkdir()
                    replacement_parent = base / "replacement-parent"
                    replacement_parent.mkdir()
                    (replacement_parent / "root").mkdir()
                    old_parent = base / "old-parent"
                    fired = False

                    def racing_lstat(path):
                        nonlocal fired
                        metadata = real_lstat(path)
                        if not fired and Path(path) == root:
                            fired = True
                            if replace_parent:
                                parent.rename(old_parent)
                                replacement_parent.rename(parent)
                            else:
                                root.rename(parent / "old-root")
                                (replacement_parent / "root").rename(root)
                        return metadata

                    with mock.patch.object(common.os, "lstat", side_effect=racing_lstat):
                        with self.assertRaisesRegex(common.CodecV2Error, "changed while its anchor"):
                            common.AnchoredRoot(root, "racing root", repository_disjoint=False)


if __name__ == "__main__":
    unittest.main()
