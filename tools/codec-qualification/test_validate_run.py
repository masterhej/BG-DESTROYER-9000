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

import test_validate_fixture_manifest as fixture_tests  # noqa: E402
import build_avif_linux as native_builder  # noqa: E402
import validate_registry as registry_validator  # noqa: E402
import validate_run as runs  # noqa: E402


LINUX_EFFECTIVE_OPTION_DELTAS = {
    "dav1d": {
        "--backend=ninja",
        "--buildtype=release",
        "--libdir=lib",
        "-Db_lto=false",
        "-Db_ndebug=true",
        "-Denable_asm=true",
        "-Denable_seek_stress=false",
        "-Dfuzzing_engine=none",
        "-Dlogging=true",
        "-Dmacos_kperf=false",
        "-Dtestdata_tests=false",
        "-Dtrim_dsp=true",
        "-Dxxhash_muxer=disabled",
    },
    "libaom": {
        "-DAOM_TARGET_CPU=x86_64",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCONFIG_HIGHWAY=0",
        "-DCONFIG_REALTIME_ONLY=0",
        "-DCONFIG_TUNE_BUTTERAUGLI=0",
        "-DCONFIG_TUNE_VMAF=0",
        "-DENABLE_NASM=1",
        "-DENABLE_WERROR=1",
        "-G=Ninja",
    },
    "libavif": {
        "-DAVIF_BUILD_GDK_PIXBUF=OFF",
        "-DAVIF_BUILD_MAN_PAGES=OFF",
        "-DAVIF_ENABLE_COMPLIANCE_WARDEN=OFF",
        "-DAVIF_ENABLE_COVERAGE=OFF",
        "-DAVIF_ENABLE_EXPERIMENTAL_EXTENDED_PIXI=OFF",
        "-DAVIF_ENABLE_EXPERIMENTAL_MINI=OFF",
        "-DAVIF_ENABLE_GOLDEN_TESTS=OFF",
        "-DAVIF_ENABLE_WERROR=ON",
        "-DAVIF_FUZZTEST=OFF",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_DISABLE_FIND_PACKAGE_PkgConfig=ON",
        "-G=Ninja",
    },
}


def _write(root: Path, relative: str, data: bytes) -> dict[str, object]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {
        "path": relative,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


def _candidate_registry(root: Path, *, widen_decode: bool = False) -> tuple[dict, dict]:
    registry = json.loads((ROOT / "codecs/candidates.json").read_text())
    candidate = registry["candidates"][0]
    if widen_decode:
        rejected = candidate["decode_contract"]["rejected_features"]
        for feature in ("clean-aperture", "icc-profile", "premultiplied-alpha"):
            rejected.remove(feature)
        candidate["decode_contract"]["transforms"]["clap"] = (
            "apply-once-before-orientation"
        )
        candidate["decode_contract"]["color"]["icc_cicp_precedence"] = "icc-first"
        candidate["decode_contract"]["alpha"]["premultiplied_input"] = (
            "unpremultiply-to-straight"
        )
        candidate["record_sha256"] = registry_validator.record_sha256(candidate)
    data = json.dumps(registry, sort_keys=True, separators=(",", ":")).encode()
    binding = _write(root, "contracts/candidates.json", data)
    return registry, binding


def _complete_decode_fixture(fixture_root: Path) -> dict:
    manifest = fixture_tests._manifest(fixture_root)
    base = manifest["cases"][0]
    accepted_classes = list(
        manifest["coverage_contract"]["avif_decode"]["accepted"]
    )
    rejected_classes = list(
        manifest["coverage_contract"]["avif_decode"]["rejected"]
    )
    cases = []
    for index in range(0, len(accepted_classes), 4):
        case = copy.deepcopy(base)
        case["case_id"] = f"accepted-{index // 4 + 1}"
        case["semantic_classes"] = accepted_classes[index : index + 4]
        cases.append(case)
    for index in range(0, len(rejected_classes), 4):
        case = {
            "case_id": f"rejected-{index // 4 + 1}",
            "gate": "avif-decode",
            "disposition": "rejected",
            "semantic_classes": rejected_classes[index : index + 4],
            "input_artifact_id": "input-avif",
            "input_pixel_facts": None,
            "expected": {
                "outcome": "typed-rejection",
                "reference_generator_id": None,
                "container_artifact_id": None,
                "rgba_artifact_id": None,
                "alpha_artifact_id": None,
                "pixel_facts": None,
                "comparison": None,
                "rejection": {
                    "error_code": "unsupported-fixture",
                    "stage": "container-probe",
                    "full_decode_started": False,
                    "partial_output_created": False,
                },
            },
        }
        cases.append(case)
    manifest["cases"] = sorted(cases, key=lambda case: case["case_id"])
    manifest["fixture_status"]["avif_decode"] = "definition-complete"
    return manifest


def _fixture(
    input_root: Path,
    *,
    complete: bool = False,
) -> tuple[dict, dict, Path]:
    fixture_root = input_root / "fixture-cache"
    fixture_root.mkdir(parents=True)
    manifest = (
        _complete_decode_fixture(fixture_root)
        if complete
        else fixture_tests._manifest(fixture_root)
    )
    data = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    binding = _write(input_root, "contracts/fixture-manifest.json", data)
    return manifest, binding, fixture_root


def _toolchain(
    input_root: Path,
    candidate: dict,
    *,
    complete: bool,
) -> dict:
    components = {
        item["component_id"]: item for item in candidate["source_components"]
    }
    component_ids = sorted(components)
    if not complete:
        component_ids = component_ids[:1]
    native = []
    for component_id in sorted(component_ids):
        component = components[component_id]
        required_options = component["required_build_options"]
        effective_key = (
            "libavif-combined" if component_id == "libavif" else component_id
        )
        effective_options = list(
            native_builder.LINUX_EFFECTIVE_BUILD_OPTIONS[effective_key]
        )
        native.append(
            {
                "component_id": component_id,
                "source_revision": component["immutable_revision"],
                "source_archive_sha256": component["source_archive"]["sha256"],
                "candidate_required_build_options": required_options,
                "candidate_required_build_options_sha256": runs._canonical_digest(
                    runs.COMPONENT_REQUIRED_BUILD_OPTIONS_CONTRACT,
                    required_options,
                ),
                "effective_build_options_contract": (
                    runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT
                ),
                "effective_build_options": effective_options,
                "effective_build_options_sha256": runs._canonical_digest(
                    runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                    effective_options,
                ),
                "candidate_required_build_options_covered": set(
                    required_options
                ).issubset(effective_options),
                "artifact": _write(
                    input_root,
                    f"native/{component_id}.a",
                    f"qualification-only {component_id}\n".encode(),
                ),
            }
        )
    return {
        "contract_id": runs.TOOLCHAIN_CONTRACT_ID,
        "compiler_id": "clang",
        "compiler_version": "clang version 19.1.7",
        "linker_id": "lld",
        "linker_version": "LLD 19.1.7",
        "rustc_version": "rustc 1.88.0 (6b00bc388 2025-06-23)",
        "cargo_version": "cargo 1.88.0 (873a06493 2025-05-10)",
        "build_systems": [
            {"name": "cmake", "version": "3.31.6"},
            {"name": "meson", "version": "1.7.0"},
        ],
        "build_command": ["scripts/build-codec-runner.sh", "--offline"],
        "environment": [],
        "native_artifacts": native,
        "offline": complete,
    }


def _descriptor(
    input_root: Path,
    *,
    complete: bool = False,
    widen_decode: bool = False,
) -> tuple[dict, dict, dict, Path]:
    registry, registry_binding = _candidate_registry(
        input_root, widen_decode=widen_decode
    )
    candidate = registry["candidates"][0]
    manifest, manifest_binding, fixture_root = _fixture(
        input_root, complete=complete
    )
    case_ids = sorted(case["case_id"] for case in manifest["cases"])
    toolchain = _toolchain(input_root, candidate, complete=complete)
    invocations = []
    cases = {case["case_id"]: case for case in manifest["cases"]}
    for case_id in case_ids:
        expected = cases[case_id]["expected"]
        invocations.append(
            {
                "case_id": case_id,
                "entrypoint": "candidate-decode",
                "arguments": ["--case", case_id],
                "environment": [],
                "timeout_milliseconds": 30_000,
                "address_space_limit_bytes": 536_870_912,
                "worker_limit": 1,
                "reference_generator_id": (
                    expected["reference_generator_id"]
                    if cases[case_id]["disposition"] == "accepted"
                    else None
                ),
            }
        )
    options = {
        "contract_id": runs.OPTIONS_CONTRACT_ID,
        "network_access": "forbidden",
        "system_codec_access": "forbidden",
        "process_isolation": "fresh-process-per-case",
        "case_invocations": invocations,
    }
    runtime = {
        "contract_id": runs.RUNTIME_CONTRACT_ID,
        "candidate_contract_sha256": runs.candidate_contract_sha256(candidate),
        "candidate_contract_relation": "exact" if complete else "diagnostic-subset",
        "capabilities": candidate["capabilities"] if complete else ["decode"],
        "linked_component_ids": [
            item["component_id"] for item in toolchain["native_artifacts"]
        ],
    }
    descriptor = {
        "schema_version": 1,
        "descriptor_id": runs.DESCRIPTOR_ID,
        "qualification_only": True,
        "run_mode": "diagnostic",
        "candidate": {
            "registry": registry_binding,
            "registry_id": registry["registry_id"],
            "candidate_id": candidate["candidate_id"],
            "candidate_record_sha256": candidate["record_sha256"],
            "candidate_contract_id": runs.CANDIDATE_CONTRACT_ID,
            "candidate_contract_sha256": runs.candidate_contract_sha256(candidate),
            "format_family": candidate["format_family"],
        },
        "fixtures": {
            "manifest": manifest_binding,
            "manifest_id": manifest["manifest_id"],
            "artifact_root_path": "fixture-cache",
            "artifact_root_contract": runs.FIXTURE_ROOT_CONTRACT,
            "artifact_root_sha256": runs.fixture_artifact_root_sha256(manifest),
            "lane": "avif-decode",
            "fixture_status": manifest["fixture_status"]["avif_decode"],
            "required_case_ids": case_ids,
        },
        "producer": {
            "application_revision": "a" * 40 if complete else "0" * 40,
            "runner": _write(input_root, "bin/codec-runner", b"qualification runner\n"),
            "target": "x86_64-unknown-linux-gnu",
            "profile": "release" if complete else "debug",
            "source_tree": "clean" if complete else "unknown",
            "build_network": "offline" if complete else "unknown",
            "toolchain": toolchain,
            "toolchain_sha256": runs._canonical_digest(
                runs.TOOLCHAIN_CONTRACT_ID, toolchain
            ),
            "runtime": runtime,
            "runtime_sha256": runs._canonical_digest(
                runs.RUNTIME_CONTRACT_ID, runtime
            ),
        },
        "execution_options": options,
        "execution_options_sha256": runs._canonical_digest(
            runs.OPTIONS_CONTRACT_ID, options
        ),
    }
    return descriptor, candidate, manifest, fixture_root


def _result_artifact(
    result_root: Path,
    relative: str,
    data: bytes,
    artifact_id: str,
    role: str,
    media_type: str,
) -> dict:
    return {
        "artifact_id": artifact_id,
        "role": role,
        **_write(result_root, relative, data),
        "media_type": media_type,
    }


def _attestation(
    context: runs.DescriptorContext,
    result_root: Path,
) -> dict:
    fixture_artifacts = {
        item["artifact_id"]: item for item in context.fixture_manifest["artifacts"]
    }
    case_results = []
    for case_id, case in context.cases.items():
        if case["disposition"] == "rejected":
            case_results.append(
                {
                    "case_id": case_id,
                    "status": "passed",
                    "observed_outcome": "typed-rejection",
                    "artifacts": [],
                    "pixel_facts": None,
                    "comparison": None,
                    "rejection": copy.deepcopy(case["expected"]["rejection"]),
                    "failure": None,
                }
            )
            continue
        expected = case["expected"]
        rgba_artifact = fixture_artifacts[expected["rgba_artifact_id"]]
        alpha_artifact = fixture_artifacts[expected["alpha_artifact_id"]]
        rgba = (context.fixture_root / rgba_artifact["path"]).read_bytes()
        alpha = (context.fixture_root / alpha_artifact["path"]).read_bytes()
        artifacts = [
            _result_artifact(
                result_root,
                f"{case_id}/observed.rgba",
                rgba,
                f"{case_id}-rgba",
                "observed-rgba",
                "application/x-bgd-rgba8",
            ),
            _result_artifact(
                result_root,
                f"{case_id}/observed.alpha",
                alpha,
                f"{case_id}-alpha",
                "observed-alpha",
                "application/x-bgd-alpha8",
            ),
        ]
        case_results.append(
            {
                "case_id": case_id,
                "status": "passed",
                "observed_outcome": "decoded-rgba8",
                "artifacts": artifacts,
                "pixel_facts": copy.deepcopy(expected["pixel_facts"]),
                "comparison": {
                    "dimensions_exact": True,
                    "alpha_exact": True,
                    "hidden_rgb_exact": True,
                    "max_rgb_channel_delta": 0,
                    "rgb_absolute_error_sum": 0,
                },
                "rejection": None,
                "failure": None,
            }
        )
    descriptor = context.descriptor
    attestation = {
        "schema_version": 1,
        "attestation_id": runs.ATTESTATION_ID,
        "attestation_sha256": "0" * 64,
        "qualification_only": True,
        "candidate_promotion_claim": False,
        "run_id": f"bgdcq-{context.descriptor_sha256}",
        "run_descriptor": {
            "sha256": context.descriptor_sha256,
            "size_bytes": len(context.descriptor_bytes),
        },
        "resolved_identity": {
            "candidate_id": descriptor["candidate"]["candidate_id"],
            "candidate_record_sha256": descriptor["candidate"][
                "candidate_record_sha256"
            ],
            "candidate_contract_sha256": descriptor["candidate"][
                "candidate_contract_sha256"
            ],
            "registry_sha256": descriptor["candidate"]["registry"]["sha256"],
            "fixture_manifest_sha256": descriptor["fixtures"]["manifest"]["sha256"],
            "fixture_artifact_root_sha256": descriptor["fixtures"][
                "artifact_root_sha256"
            ],
            "producer_revision": descriptor["producer"]["application_revision"],
            "runner_sha256": descriptor["producer"]["runner"]["sha256"],
            "target": descriptor["producer"]["target"],
            "toolchain_sha256": descriptor["producer"]["toolchain_sha256"],
            "runtime_sha256": descriptor["producer"]["runtime_sha256"],
            "execution_options_sha256": descriptor["execution_options_sha256"],
        },
        "started_at_utc": "2026-08-09T12:00:00Z",
        "finished_at_utc": "2026-08-09T12:00:01Z",
        "duration_milliseconds": 1000,
        "case_results_sha256": runs.case_results_sha256(case_results),
        "result_artifacts_root_contract": runs.RESULT_ROOT_CONTRACT,
        "result_artifacts_root_sha256": runs.result_artifact_root_sha256(case_results),
        "run_status": "passed",
        "promotion_evidence_eligible": False,
        "case_results": case_results,
    }
    attestation["attestation_sha256"] = runs.attestation_sha256(attestation)
    return attestation


class CodecRunTests(unittest.TestCase):
    def test_schemas_are_strict_qualification_only_contracts(self) -> None:
        descriptor_schema = json.loads(
            (ROOT / "codecs/qualification/v1/run-descriptor.schema.json").read_text()
        )
        result_schema = json.loads(
            (ROOT / "codecs/qualification/v1/result-attestation.schema.json").read_text()
        )
        self.assertEqual(
            descriptor_schema["properties"]["qualification_only"], {"const": True}
        )
        self.assertEqual(
            result_schema["properties"]["candidate_promotion_claim"], {"const": False}
        )
        self.assertEqual(
            descriptor_schema["properties"]["run_mode"], {"const": "diagnostic"}
        )
        self.assertEqual(
            result_schema["properties"]["promotion_evidence_eligible"],
            {"const": False},
        )
        native_schema = descriptor_schema["$defs"]["nativeArtifact"]
        self.assertIn("candidate_required_build_options", native_schema["required"])
        self.assertIn("effective_build_options", native_schema["required"])
        self.assertEqual(
            native_schema["properties"]["effective_build_options_contract"],
            {"const": runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT},
        )
        self.assertFalse((ROOT / "codecs/qualification/v1/run-descriptor.json").exists())
        self.assertFalse((ROOT / "codecs/qualification/v1/result-attestation.json").exists())

    def test_diagnostic_descriptor_and_exact_result_validate_without_promotion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(input_root)
            data = json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode()
            context = runs.decode_descriptor(data, input_root=input_root)
            attestation = _attestation(context, result_root)
            loaded = runs.decode_attestation(
                json.dumps(attestation, sort_keys=True, separators=(",", ":")).encode(),
                context=context,
                result_root=result_root,
            )
            self.assertEqual(loaded["run_status"], "passed")
            self.assertFalse(loaded["promotion_evidence_eligible"])
            self.assertFalse(loaded["candidate_promotion_claim"])

    def test_linux_effective_options_include_the_exact_offline_builder_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, candidate, _, _ = _descriptor(input_root, complete=True)
            components = {
                item["component_id"]: item for item in candidate["source_components"]
            }
            native = {
                item["component_id"]: item
                for item in descriptor["producer"]["toolchain"]["native_artifacts"]
            }
            for component_id, expected_delta in LINUX_EFFECTIVE_OPTION_DELTAS.items():
                with self.subTest(component_id=component_id):
                    required = set(components[component_id]["required_build_options"])
                    effective = set(native[component_id]["effective_build_options"])
                    self.assertEqual(effective - required, expected_delta)
                    self.assertTrue(
                        native[component_id][
                            "candidate_required_build_options_covered"
                        ]
                    )

    def test_effective_option_hash_coverage_and_conflicts_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(input_root)
            native = descriptor["producer"]["toolchain"]["native_artifacts"][0]
            required_option = native["candidate_required_build_options"][0]
            native["effective_build_options"].remove(required_option)
            native["effective_build_options_sha256"] = runs._canonical_digest(
                runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                native["effective_build_options"],
            )
            with self.assertRaisesRegex(
                runs.CodecRunError,
                "coverage claim disagrees",
            ):
                runs.decode_descriptor(
                    json.dumps(descriptor).encode(), input_root=input_root
                )

        for unset_expression in ("-UBUILD_*", "-UBUILD?SHARED", "-U[AB]UILD"):
            with self.subTest(unset_expression=unset_expression):
                with tempfile.TemporaryDirectory() as directory:
                    input_root = Path(directory)
                    descriptor, _, _, _ = _descriptor(input_root, complete=True)
                    native = descriptor["producer"]["toolchain"]["native_artifacts"][0]
                    native["effective_build_options"].append(unset_expression)
                    native["effective_build_options_sha256"] = runs._canonical_digest(
                        runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                        native["effective_build_options"],
                    )
                    with self.assertRaisesRegex(
                        runs.CodecRunError,
                        "globbing expressions are forbidden",
                    ):
                        runs.decode_descriptor(
                            json.dumps(descriptor).encode(), input_root=input_root
                        )

        for required, overriding in (
            ("--default-library=static", "-Ddefault_library=shared"),
            ("--wrap-mode=nodownload", "-Dwrap_mode=forcefallback"),
            ("--buildtype=release", "-Dbuildtype=debug"),
            ("--backend=ninja", "-Dbackend=vs"),
            ("--libdir=lib", "-Dlibdir=lib64"),
            ("-DBUILD_SHARED_LIBS=OFF", "-UBUILD_SHARED_LIBS"),
            ("-Dbitdepths=8", "-Ubitdepths"),
            ("-G=Ninja", "-GUnix Makefiles"),
        ):
            with self.subTest(required=required, overriding=overriding):
                with tempfile.TemporaryDirectory() as directory:
                    input_root = Path(directory)
                    descriptor, _, _, _ = _descriptor(input_root, complete=True)
                    native = next(
                        item
                        for item in descriptor["producer"]["toolchain"][
                            "native_artifacts"
                        ]
                        if required in item["effective_build_options"]
                    )
                    native["effective_build_options"].append(overriding)
                    native["effective_build_options_sha256"] = runs._canonical_digest(
                        runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                        native["effective_build_options"],
                    )
                    descriptor["producer"]["toolchain_sha256"] = runs._canonical_digest(
                        runs.TOOLCHAIN_CONTRACT_ID,
                        descriptor["producer"]["toolchain"],
                    )
                    with self.assertRaisesRegex(
                        runs.CodecRunError,
                        "duplicate effective option keys after semantic normalization",
                    ):
                        runs.decode_descriptor(
                            json.dumps(descriptor).encode(), input_root=input_root
                        )

        with self.assertRaisesRegex(
            runs.CodecRunError,
            "duplicate effective option keys after semantic normalization",
        ):
            runs._ordered_effective_build_options(
                ["--prefix=/qualification/a", "-Dprefix=/qualification/b"],
                "effective_options",
            )

        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(input_root)
            native = descriptor["producer"]["toolchain"]["native_artifacts"][0]
            native["effective_build_options"].append("-Dbitdepths=10")
            native["effective_build_options_sha256"] = runs._canonical_digest(
                runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                native["effective_build_options"],
            )
            with self.assertRaisesRegex(
                runs.CodecRunError,
                "duplicate effective option keys",
            ):
                runs.decode_descriptor(
                    json.dumps(descriptor).encode(), input_root=input_root
                )

    def test_non_linux_target_binds_its_own_complete_effective_options(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(
                input_root, complete=True, widen_decode=True
            )
            descriptor["run_mode"] = "diagnostic"
            descriptor["producer"]["target"] = "x86_64-pc-windows-msvc"
            for native in descriptor["producer"]["toolchain"]["native_artifacts"]:
                effective_options = [
                    *native["candidate_required_build_options"],
                    "-DBG_TARGET=x86_64-pc-windows-msvc",
                ]
                native["effective_build_options"] = effective_options
                native["effective_build_options_sha256"] = runs._canonical_digest(
                    runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                    effective_options,
                )
                native["candidate_required_build_options_covered"] = True
            descriptor["producer"]["toolchain_sha256"] = runs._canonical_digest(
                runs.TOOLCHAIN_CONTRACT_ID,
                descriptor["producer"]["toolchain"],
            )
            context = runs.decode_descriptor(
                json.dumps(descriptor).encode(), input_root=input_root
            )
            self.assertFalse(context.promotion_capable)

    def test_native_artifact_must_bind_candidate_required_options_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(input_root)
            native = descriptor["producer"]["toolchain"]["native_artifacts"][0]
            added = "-DBG_DIAGNOSTIC_ONLY=ON"
            required_options = sorted(
                [*native["candidate_required_build_options"], added]
            )
            native["candidate_required_build_options"] = required_options
            native["candidate_required_build_options_sha256"] = runs._canonical_digest(
                runs.COMPONENT_REQUIRED_BUILD_OPTIONS_CONTRACT,
                required_options,
            )
            native["effective_build_options"].append(added)
            native["effective_build_options_sha256"] = runs._canonical_digest(
                runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                native["effective_build_options"],
            )
            native["candidate_required_build_options_covered"] = True
            descriptor["producer"]["toolchain_sha256"] = runs._canonical_digest(
                runs.TOOLCHAIN_CONTRACT_ID,
                descriptor["producer"]["toolchain"],
            )
            with self.assertRaisesRegex(
                runs.CodecRunError,
                "does not bind the candidate's exact ordered required build options",
            ):
                runs.decode_descriptor(
                    json.dumps(descriptor).encode(), input_root=input_root
                )

    def test_v1_rejects_promotion_mode_while_interlocks_remain_open(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(input_root, complete=True)
            descriptor["run_mode"] = "promotion-evidence"
            with self.assertRaisesRegex(
                runs.CodecRunError,
                "qualification run v1 is diagnostic-only",
            ):
                runs.decode_descriptor(json.dumps(descriptor).encode(), input_root=input_root)

    def test_complete_widened_diagnostic_pass_cannot_become_promotion_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(
                input_root, complete=True, widen_decode=True
            )
            data = json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode()
            context = runs.decode_descriptor(data, input_root=input_root)
            attestation = _attestation(context, result_root)
            loaded = runs.decode_attestation(
                json.dumps(attestation, sort_keys=True, separators=(",", ":")).encode(),
                context=context,
                result_root=result_root,
            )
            self.assertFalse(loaded["promotion_evidence_eligible"])
            self.assertFalse(loaded["candidate_promotion_claim"])

            attestation["promotion_evidence_eligible"] = True
            attestation["attestation_sha256"] = runs.attestation_sha256(attestation)
            with self.assertRaisesRegex(
                runs.CodecRunError,
                "must set promotion_evidence_eligible=false",
            ):
                runs.decode_attestation(
                    json.dumps(attestation).encode(),
                    context=context,
                    result_root=result_root,
                )

    def test_decoder_only_runtime_remains_nonpromotable_diagnostic_subset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(
                input_root, complete=True, widen_decode=True
            )
            libavif = next(
                item
                for item in descriptor["producer"]["toolchain"]["native_artifacts"]
                if item["component_id"] == "libavif"
            )
            effective_options = [
                option
                for option in libavif["effective_build_options"]
                if option not in {"-DAVIF_CODEC_AOM=SYSTEM", "-DAVIF_CODEC_AOM_ENCODE=ON"}
            ]
            effective_options.append("-DAVIF_CODEC_AOM=OFF")
            libavif["effective_build_options"] = effective_options
            libavif["effective_build_options_sha256"] = runs._canonical_digest(
                runs.COMPONENT_EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                effective_options,
            )
            libavif["candidate_required_build_options_covered"] = False
            descriptor["producer"]["toolchain_sha256"] = runs._canonical_digest(
                runs.TOOLCHAIN_CONTRACT_ID, descriptor["producer"]["toolchain"]
            )
            descriptor["producer"]["runtime"][
                "candidate_contract_relation"
            ] = "diagnostic-subset"
            descriptor["producer"]["runtime_sha256"] = runs._canonical_digest(
                runs.RUNTIME_CONTRACT_ID, descriptor["producer"]["runtime"]
            )
            context = runs.decode_descriptor(
                json.dumps(descriptor).encode(), input_root=input_root
            )
            self.assertFalse(context.promotion_capable)

    def test_missing_case_or_failed_status_cannot_claim_evidence_eligibility(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(
                input_root, complete=True, widen_decode=True
            )
            context = runs.decode_descriptor(
                json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode(),
                input_root=input_root,
            )
            missing = _attestation(context, result_root)
            missing["case_results"].pop()
            missing["case_results_sha256"] = runs.case_results_sha256(
                missing["case_results"]
            )
            missing["result_artifacts_root_sha256"] = runs.result_artifact_root_sha256(
                missing["case_results"]
            )
            missing["attestation_sha256"] = runs.attestation_sha256(missing)
            with self.assertRaisesRegex(runs.CodecRunError, "cover every descriptor case"):
                runs.decode_attestation(
                    json.dumps(missing).encode(),
                    context=context,
                    result_root=result_root,
                )

            failed = _attestation(context, result_root)
            first = failed["case_results"][0]
            first["status"] = "failed"
            first["observed_outcome"] = "runner-error"
            first["artifacts"] = []
            first["pixel_facts"] = None
            first["comparison"] = None
            first["failure"] = {
                "error_code": "comparison-failed",
                "message": "The exact fixture comparison did not pass.",
            }
            failed["run_status"] = "failed"
            failed["promotion_evidence_eligible"] = True
            failed["case_results_sha256"] = runs.case_results_sha256(
                failed["case_results"]
            )
            failed["result_artifacts_root_sha256"] = runs.result_artifact_root_sha256(
                failed["case_results"]
            )
            failed["attestation_sha256"] = runs.attestation_sha256(failed)
            with self.assertRaisesRegex(
                runs.CodecRunError, "must set promotion_evidence_eligible=false"
            ):
                runs.decode_attestation(
                    json.dumps(failed).encode(),
                    context=context,
                    result_root=result_root,
                )

    def test_candidate_registry_fixture_runner_and_native_hashes_are_verified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_root = Path(directory)
            descriptor, _, _, _ = _descriptor(input_root)
            (input_root / descriptor["producer"]["runner"]["path"]).write_bytes(
                b"tampered runner bytes\n"
            )
            with self.assertRaisesRegex(runs.CodecRunError, "size mismatch|hash mismatch"):
                runs.decode_descriptor(json.dumps(descriptor).encode(), input_root=input_root)

    def test_result_raw_planes_hashes_facts_and_comparison_are_recomputed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(input_root)
            context = runs.decode_descriptor(
                json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode(),
                input_root=input_root,
            )
            attestation = _attestation(context, result_root)
            case = attestation["case_results"][0]
            case["comparison"]["max_rgb_channel_delta"] = 1
            attestation["case_results_sha256"] = runs.case_results_sha256(
                attestation["case_results"]
            )
            attestation["attestation_sha256"] = runs.attestation_sha256(attestation)
            with self.assertRaisesRegex(runs.CodecRunError, "comparison does not match raw bytes"):
                runs.decode_attestation(
                    json.dumps(attestation).encode(),
                    context=context,
                    result_root=result_root,
                )

    def test_accepted_case_cannot_pass_as_candidate_specific_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(input_root)
            context = runs.decode_descriptor(
                json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode(),
                input_root=input_root,
            )
            attestation = _attestation(context, result_root)
            case = attestation["case_results"][0]
            case["observed_outcome"] = "typed-rejection"
            case["artifacts"] = []
            case["pixel_facts"] = None
            case["comparison"] = None
            case["rejection"] = {
                "error_code": "unsupported-icc",
                "stage": "container-probe",
                "full_decode_started": False,
                "partial_output_created": False,
            }
            attestation["case_results_sha256"] = runs.case_results_sha256(
                attestation["case_results"]
            )
            attestation["result_artifacts_root_sha256"] = runs.result_artifact_root_sha256(
                attestation["case_results"]
            )
            attestation["attestation_sha256"] = runs.attestation_sha256(attestation)
            with self.assertRaisesRegex(
                runs.CodecRunError, "accepted fixture case cannot pass|observed outcome differs"
            ):
                runs.decode_attestation(
                    json.dumps(attestation).encode(),
                    context=context,
                    result_root=result_root,
                )

    def test_duplicate_keys_traversal_symlink_and_self_hash_fail_closed(self) -> None:
        with self.assertRaisesRegex(runs.CodecRunError, "duplicate JSON key"):
            runs.decode_descriptor(
                b'{"schema_version":1,"schema_version":1}', input_root=ROOT
            )
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(input_root)
            traversal = copy.deepcopy(descriptor)
            traversal["candidate"]["registry"]["path"] = "../candidates.json"
            with self.assertRaisesRegex(runs.CodecRunError, "unsafe path component"):
                runs.decode_descriptor(json.dumps(traversal).encode(), input_root=input_root)

            target = input_root / "actual-runner"
            target.write_bytes(b"qualification runner\n")
            runner_path = input_root / descriptor["producer"]["runner"]["path"]
            runner_path.unlink()
            runner_path.symlink_to(target)
            with self.assertRaisesRegex(runs.CodecRunError, "must not use symlinks"):
                runs.decode_descriptor(json.dumps(descriptor).encode(), input_root=input_root)

            runner_path.unlink()
            runner_path.write_bytes(b"qualification runner\n")
            context = runs.decode_descriptor(
                json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode(),
                input_root=input_root,
            )
            attestation = _attestation(context, result_root)
            attestation["attestation_sha256"] = "f" * 64
            with self.assertRaisesRegex(runs.CodecRunError, "self-hash mismatch"):
                runs.decode_attestation(
                    json.dumps(attestation).encode(),
                    context=context,
                    result_root=result_root,
                )

    def test_input_and_result_roots_must_be_disjoint_from_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            input_root = base / "inputs"
            result_root = base / "results"
            input_root.mkdir()
            result_root.mkdir()
            descriptor, _, _, _ = _descriptor(input_root)
            descriptor_data = json.dumps(
                descriptor, sort_keys=True, separators=(",", ":")
            ).encode()
            for forbidden_input in (ROOT, ROOT.parent):
                with self.subTest(forbidden_input=forbidden_input):
                    with self.assertRaisesRegex(
                        runs.CodecRunError, "disjoint from the repository"
                    ):
                        runs.decode_descriptor(
                            descriptor_data, input_root=forbidden_input
                        )

            context = runs.decode_descriptor(descriptor_data, input_root=input_root)
            attestation = _attestation(context, result_root)
            attestation_data = json.dumps(
                attestation, sort_keys=True, separators=(",", ":")
            ).encode()
            for forbidden_result in (ROOT, ROOT.parent):
                with self.subTest(forbidden_result=forbidden_result):
                    with self.assertRaisesRegex(
                        runs.CodecRunError, "disjoint from the repository"
                    ):
                        runs.decode_attestation(
                            attestation_data,
                            context=context,
                            result_root=forbidden_result,
                        )


if __name__ == "__main__":
    unittest.main()
