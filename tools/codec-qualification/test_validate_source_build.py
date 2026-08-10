from __future__ import annotations

import copy
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import validate_source_build as validator


def _identity(path: str, *, size: int = 0, digest: str = "1" * 64) -> dict[str, object]:
    return {"path": path, "sha256": digest, "size_bytes": size}


def _valid_command(run_id: str = "clean-1", sequence: int = 1) -> dict[str, object]:
    expected = validator.EXPECTED_COMMANDS[sequence - 1]
    label = expected["label"]
    return {
        "ambient_environment_cleared": True,
        "argv": copy.deepcopy(expected["argv"]),
        "cwd": expected["cwd"],
        "environment": copy.deepcopy(expected["environment"]),
        "exit_code": 0,
        "label": label,
        "network_namespace": "bubblewrap-unshare-net",
        "stderr": _identity(
            f"{run_id}/logs/{sequence:02d}-{label}.stderr.log"
        ),
        "stdout": _identity(
            f"{run_id}/logs/{sequence:02d}-{label}.stdout.log"
        ),
        "virtual_build_root": "<SANDBOX_BUILD_ROOT>",
    }


def _valid_observation_logs() -> dict[str, bytes]:
    logs: dict[str, bytes] = {}
    for artifact_id in validator.STATIC_ARTIFACT_ORDER:
        required = validator.ARTIFACTS[artifact_id]["required"]
        logs[f"symbols-{artifact_id}.stdout"] = "".join(
            f"00000000 T {symbol}\n" for symbol in required
        ).encode("utf-8")
        logs[f"symbols-{artifact_id}.stderr"] = b""
    logs["combined-runtime-probe.stdout"] = (
        "\n".join(validator.RUNTIME_PROBE_LINES) + "\n"
    ).encode("utf-8")
    logs["combined-runtime-probe.stderr"] = b""
    logs["combined-dynamic-inventory.stdout"] = (
        " 0x0000000000000001 (NEEDED) Shared library: [libm.so.6]\n"
        " 0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n"
    ).encode("utf-8")
    logs["combined-dynamic-inventory.stderr"] = b""
    return logs


def _minimal_report_with_current_candidate() -> dict[str, object]:
    candidate, registry_identity = validator._load_current_candidate()
    candidate_binding = validator._expected_candidate_binding(
        candidate, registry_identity
    )
    return {
        "candidate": candidate_binding,
        "claims": {
            "all_release_targets_reproduced": False,
            "candidate_promotion_claim": False,
            "combined_runtime_probe_aom_encode_dav1d_decode_succeeded": True,
            "combined_runtime_probe_executable_bound": True,
            "decoder_only_artifact_is_exact_candidate_runtime": False,
            "linux_x64_same_host_path_normalized_two_clean_build_identity_matched": True,
            "path_independent_reproducibility": False,
        },
        "native_inventory": {},
        "network_policy": {},
        "path_normalization": {},
        "producer": {},
        "promotion_eligible": False,
        "qualification_only": True,
        "report_id": validator.REPORT_ID,
        "reproducibility": {},
        "schema_version": 4,
        "source_snapshot_policy": {},
        "sources": [],
        "toolchain": {},
    }


def _write_bound_file(root: Path, relative: str, data: bytes) -> dict[str, object]:
    path = root.joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return _identity(
        relative,
        size=len(data),
        digest=hashlib.sha256(data).hexdigest(),
    )


def _current_producer_identities() -> dict[str, object]:
    producer: dict[str, object] = {}
    for producer_id, relative in validator.PRODUCER_PATHS.items():
        data = validator._read_verified(
            validator.REPOSITORY_ROOT.joinpath(*relative.split("/")),
            f"synthetic producer {producer_id}",
            maximum=validator.MAX_REPOSITORY_FILE_BYTES,
            minimum=1,
        )
        producer[producer_id] = _identity(
            relative,
            size=len(data),
            digest=hashlib.sha256(data).hexdigest(),
        )
    return producer


def _exact_toolchain() -> dict[str, object]:
    return {
        "executables": {
            name: {
                "invoked_path": validator.TOOL_PATHS[name][0],
                "path": validator.TOOL_PATHS[name][1],
                "sha256": validator.TOOL_IDENTITIES[name][0],
                "size_bytes": validator.TOOL_IDENTITIES[name][1],
                "version": version,
            }
            for name, version in validator.TOOL_VERSIONS.items()
        },
        "transitive_host_toolchain_fully_content_addressed": False,
        "transitive_identity_blocker": (
            "Compiler subprograms, system headers/libraries, Python modules used by "
            "Meson, libc, and the kernel are not yet a closed source-build bundle."
        ),
        "versions": dict(validator.TOOL_VERSIONS),
    }


def _build_synthetic_bundle(
    root: Path,
) -> tuple[
    Path,
    dict[str, object],
    dict[str, object],
    dict[str, dict[str, object]],
    dict[str, object],
]:
    candidate_binding: dict[str, object] = {
        "contract": "synthetic-source-build-candidate-v1"
    }
    components: list[dict[str, object]] = []
    sources: list[dict[str, object]] = []
    for component_id in ("dav1d", "libaom", "libavif"):
        source_bytes = f"synthetic source archive for {component_id}\n".encode()
        digest = hashlib.sha256(source_bytes).hexdigest()
        version = f"synthetic-{component_id}-1"
        relative = f"inputs/{component_id}.{digest}.source-archive"
        _write_bound_file(root, relative, source_bytes)
        components.append(
            {
                "component_id": component_id,
                "source_archive": {
                    "sha256": digest,
                    "size_bytes": len(source_bytes),
                },
                "version": version,
            }
        )
        sources.append(
            {
                "component_id": component_id,
                "fsynced_no_follow_snapshot": True,
                "path": relative,
                "sha256": digest,
                "size_bytes": len(source_bytes),
                "snapshot_used_for_every_extraction": True,
                "source_path_recorded": False,
                "version": version,
            }
        )
    candidate: dict[str, object] = {
        "candidate_id": validator.CANDIDATE_ID,
        "record_sha256": "9" * 64,
        "source_components": components,
    }

    artifact_contracts: dict[str, dict[str, object]] = {}
    artifact_payloads: dict[str, bytes] = {}
    for artifact_id in validator.ARTIFACT_ORDER:
        if artifact_id == "combined-runtime-probe":
            payload = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + b">\x00synthetic probe\n"
        else:
            payload = b"!<arch>\n" + f"synthetic {artifact_id}\n".encode()
        artifact_payloads[artifact_id] = payload
        artifact_contracts[artifact_id] = {
            "filename": validator.ARTIFACTS[artifact_id]["filename"],
            "scope": validator.ARTIFACTS[artifact_id]["scope"],
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }
        if artifact_id in validator.STATIC_ARTIFACT_ORDER:
            artifact_contracts[artifact_id].update(
                {
                    "required": [f"required_{artifact_id.replace('-', '_')}"],
                    "forbidden": [f"forbidden_{artifact_id.replace('-', '_')}"],
                }
            )

    combined = artifact_contracts["libavif-combined-candidate-stack"]
    reproducibility: dict[str, object] = {
        "all_recorded_artifact_identities_matched": True,
        "all_recorded_static_identities_matched": True,
        "candidate_runtime_identity": [
            combined["sha256"],
            combined["size_bytes"],
            combined["scope"],
        ],
        "clean_build_count": 2,
        "cross_run_artifacts_byte_identical": True,
        "cross_run_static_artifacts_byte_identical": True,
        "decoder_only_identity_is_candidate_runtime": False,
        "decoder_only_parity_bridge_present": False,
        "path_independent_reproducibility": False,
        "path_normalized_at_fixed_virtual_root": True,
        "runtime_probe_executable_bound": True,
        "runtime_probe_identity": [
            artifact_contracts["combined-runtime-probe"]["sha256"],
            artifact_contracts["combined-runtime-probe"]["size_bytes"],
            artifact_contracts["combined-runtime-probe"]["scope"],
        ],
        "runtime_probe_roundtrip_contract": (
            validator.RUNTIME_PROBE_ROUNDTRIP_CONTRACT
        ),
        "runtime_probe_roundtrip_succeeded": True,
    }

    runs: list[dict[str, object]] = []
    for run_number in (1, 2):
        run_id = f"clean-{run_number}"
        artifacts: list[dict[str, object]] = []
        for artifact_id in validator.ARTIFACT_ORDER:
            contract = artifact_contracts[artifact_id]
            relative = (
                f"{run_id}/artifacts/{artifact_id}/{contract['filename']}"
            )
            identity = _write_bound_file(
                root, relative, artifact_payloads[artifact_id]
            )
            if artifact_id == "combined-runtime-probe":
                root.joinpath(*relative.split("/")).chmod(0o500)
            artifacts.append(
                {
                    "artifact_id": artifact_id,
                    **identity,
                    "scope": contract["scope"],
                }
            )

        commands: list[dict[str, object]] = []
        for sequence, command_label in enumerate(validator.COMMAND_LABELS, start=1):
            command = _valid_command(run_id, sequence)
            if command_label.startswith("symbols-"):
                artifact_id = command_label.removeprefix("symbols-")
                stdout_bytes = "".join(
                    f"00000000 T {name}\n"
                    for name in artifact_contracts[artifact_id]["required"]
                ).encode()
            elif command_label == "combined-runtime-probe":
                stdout_bytes = (
                    "\n".join(validator.RUNTIME_PROBE_LINES) + "\n"
                ).encode()
            elif command_label == "combined-dynamic-inventory":
                stdout_bytes = (
                    " 0x1 (NEEDED) Shared library: [libm.so.6]\n"
                    " 0x1 (NEEDED) Shared library: [libc.so.6]\n"
                ).encode()
            else:
                stdout_bytes = f"{run_id} {command_label} completed\n".encode()
            stdout = _write_bound_file(
                root, command["stdout"]["path"], stdout_bytes
            )
            stderr = _write_bound_file(root, command["stderr"]["path"], b"")
            command["stdout"] = stdout
            command["stderr"] = stderr
            commands.append(command)

        runs.append(
            {
                "artifacts": artifacts,
                "combined_dynamic_dependencies": list(
                    validator.DYNAMIC_DEPENDENCIES
                ),
                "combined_runtime_probe": list(validator.RUNTIME_PROBE_LINES),
                "commands": commands,
                "fresh_source_extractions": True,
                "run_id": run_id,
                "symbol_contracts": {
                    artifact_id: {
                        "forbidden_absent": artifact_contracts[artifact_id][
                            "forbidden"
                        ],
                        "required_present": artifact_contracts[artifact_id][
                            "required"
                        ],
                    }
                    for artifact_id in validator.STATIC_ARTIFACT_ORDER
                },
            }
        )

    inventory = {
        "candidate": candidate_binding,
        "inventory_id": validator.INVENTORY_ID,
        "path_normalization": validator.PATH_NORMALIZATION,
        "promotion_eligible": False,
        "qualification_only": True,
        "reproducibility": reproducibility,
        "runs": runs,
        "schema_version": 3,
        "scope": {
            "combined_candidate_native_stack": [
                "dav1d-static",
                "libaom-encode-static",
                "libavif-combined-candidate-stack",
            ],
            "decoder_backend_only_diagnostic": [
                "dav1d-static",
                "libavif-decoder-backend-only-diagnostic",
            ],
            "combined_candidate_runtime_probe": ["combined-runtime-probe"],
            "decoder_only_has_candidate_parity_bridge": False,
        },
        "target": validator.TARGET,
    }
    inventory_bytes = validator._canonical_json(inventory)
    inventory_digest = hashlib.sha256(inventory_bytes).hexdigest()
    inventory_identity = _write_bound_file(
        root,
        f"evidence/native-inventory.{inventory_digest}.json",
        inventory_bytes,
    )

    report = {
        "candidate": candidate_binding,
        "claims": {
            "all_release_targets_reproduced": False,
            "candidate_promotion_claim": False,
            "combined_runtime_probe_aom_encode_dav1d_decode_succeeded": True,
            "combined_runtime_probe_executable_bound": True,
            "decoder_only_artifact_is_exact_candidate_runtime": False,
            "linux_x64_same_host_path_normalized_two_clean_build_identity_matched": True,
            "path_independent_reproducibility": False,
        },
        "native_inventory": inventory_identity,
        "network_policy": {
            "build_commands_in_new_network_namespace": True,
            "cmake_fetchcontent_fully_disconnected": True,
            "driver_fetches": False,
            "host_pkg_config_disabled_or_isolated": True,
            "mechanism": "bubblewrap-0.11.2-unshare-net",
            "meson_wrap_mode": "nodownload",
        },
        "path_normalization": validator.PATH_NORMALIZATION,
        "producer": _current_producer_identities(),
        "promotion_eligible": False,
        "qualification_only": True,
        "report_id": validator.REPORT_ID,
        "reproducibility": reproducibility,
        "schema_version": 4,
        "source_snapshot_policy": {
            "extraction_uses_verified_in_memory_snapshot_bytes": True,
            "originals_opened_no_follow": True,
            "snapshots_fsynced_before_use": True,
            "source_fstat_checked_before_and_after_copy": True,
        },
        "sources": sources,
        "toolchain": _exact_toolchain(),
    }
    report_bytes = validator._canonical_json(report)
    report_digest = hashlib.sha256(report_bytes).hexdigest()
    report_path = root / "evidence" / f"source-build-report.{report_digest}.json"
    report_path.write_bytes(report_bytes)
    return report_path, candidate, candidate_binding, artifact_contracts, reproducibility


class SourceBuildJsonTests(unittest.TestCase):
    def test_canonical_json_accepts_one_exact_encoding(self) -> None:
        payload = {"a": [1, True, None], "b": "value"}
        data = validator._canonical_json(payload)
        self.assertEqual(validator.decode_canonical_json(data, "test payload"), payload)

    def test_duplicate_keys_fail_closed(self) -> None:
        with self.assertRaisesRegex(validator.SourceBuildValidationError, "duplicate JSON key"):
            validator.decode_canonical_json(b'{"a":1,"a":2}\n', "test payload")

    def test_float_and_noncanonical_encodings_fail_closed(self) -> None:
        with self.assertRaisesRegex(validator.SourceBuildValidationError, "floating-point"):
            validator.decode_canonical_json(b'{"a":1.0}\n', "test payload")
        with self.assertRaisesRegex(validator.SourceBuildValidationError, "canonical"):
            validator.decode_canonical_json(b'{ "a": 1 }\n', "test payload")

    def test_exact_key_and_integer_types_fail_closed(self) -> None:
        with self.assertRaisesRegex(validator.SourceBuildValidationError, "unexpected"):
            validator._identity(
                {**_identity("bound/file"), "extra": True},
                "identity",
                maximum=10,
            )
        with self.assertRaisesRegex(validator.SourceBuildValidationError, "integer"):
            validator._identity(
                _identity("bound/file", size=True), "identity", maximum=10
            )


class SourceBuildPathTests(unittest.TestCase):
    def test_relative_paths_reject_traversal_absolute_and_platform_aliases(self) -> None:
        for raw in ("../escape", "a/../escape", "/absolute", "a\\b", "C:escape"):
            with self.subTest(raw=raw), self.assertRaises(
                validator.SourceBuildValidationError
            ):
                validator._relative_path(raw, "untrusted path")

    def test_containment_rejects_parent_and_leaf_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir()
            (real / "file").write_bytes(b"payload")
            (root / "parent-link").symlink_to(real, target_is_directory=True)
            (root / "leaf-link").symlink_to(real / "file")
            with self.assertRaisesRegex(
                validator.SourceBuildValidationError, "symlinked"
            ):
                validator._contained_file(root, "parent-link/file", "parent link")
            with self.assertRaisesRegex(
                validator.SourceBuildValidationError, "symlinked"
            ):
                validator._contained_file(root, "leaf-link", "leaf link")

    def test_report_filename_must_match_its_own_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "evidence"
            evidence.mkdir()
            report = evidence / f"source-build-report.{'1' * 64}.json"
            report.write_bytes(validator._canonical_json({}))
            with self.assertRaisesRegex(
                validator.SourceBuildValidationError, "hash mismatch"
            ):
                validator.validate_source_build(report, root)

    def test_bundle_reader_anchors_root_and_rejects_replaced_parent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "bundle"
            payload = root / "payload"
            payload.mkdir(parents=True)
            trusted = b"trusted payload"
            (payload / "file").write_bytes(trusted)
            digest = hashlib.sha256(trusted).hexdigest()

            with validator._BundleReader(root) as reader:
                moved_root = base / "moved-bundle"
                root.rename(moved_root)
                outside = base / "outside-root"
                outside.mkdir()
                (outside / "file").write_bytes(trusted)
                root.symlink_to(outside, target_is_directory=True)
                self.assertEqual(
                    reader.read(
                        "payload/file",
                        "anchored payload",
                        maximum=1024,
                        expected_size=len(trusted),
                        expected_sha256=digest,
                    ),
                    trusted,
                )

                moved_payload = moved_root / "payload-original"
                (moved_root / "payload").rename(moved_payload)
                (moved_root / "payload").symlink_to(
                    outside, target_is_directory=True
                )
                with self.assertRaisesRegex(
                    validator.SourceBuildValidationError, "without following symlinks"
                ):
                    reader.read(
                        "payload/file",
                        "replaced parent",
                        maximum=1024,
                        expected_size=len(trusted),
                        expected_sha256=digest,
                    )


class SourceBuildContractTests(unittest.TestCase):
    def test_v4_contract_identifiers_and_roundtrip_are_exact(self) -> None:
        self.assertEqual(
            validator.REPORT_ID, "bgd-avif-source-build-linux-x64-v4"
        )
        self.assertEqual(validator.INVENTORY_ID, "bgd-avif-native-linux-x64-v3")
        self.assertEqual(
            validator.RUNTIME_PROBE_ROUNDTRIP_CONTRACT,
            "fixed-in-memory-rgba8-2x2-aom-encode-dav1d-decode-v1",
        )
        self.assertEqual(
            validator.RUNTIME_PROBE_LINES[-1],
            "roundtrip=fixed-rgba8-2x2-aom-encode-dav1d-decode-ok",
        )
        self.assertEqual(
            validator.ARTIFACTS["combined-runtime-probe"]["sha256"],
            "c4cb26d2a273c22fea563819ac6cb3438164f0c8a83c73157988d5a18ffcc114",
        )
        self.assertEqual(
            validator.ARTIFACTS["combined-runtime-probe"]["size_bytes"],
            7_904_344,
        )

    def test_candidate_binding_tracks_current_same_handle_registry_bytes(self) -> None:
        candidate, registry_identity = validator._load_current_candidate()
        binding = validator._expected_candidate_binding(candidate, registry_identity)
        registry_bytes = validator._read_verified(
            validator.REGISTRY_PATH,
            "test registry",
            maximum=validator.MAX_REGISTRY_BYTES,
        )
        self.assertEqual(binding["candidate_id"], validator.CANDIDATE_ID)
        self.assertEqual(
            binding["candidate_record_sha256"], candidate["record_sha256"]
        )
        self.assertEqual(
            binding["registry"]["sha256"], hashlib.sha256(registry_bytes).hexdigest()
        )
        source_drift = copy.deepcopy(candidate)
        source_drift["source_components"][0]["source_archive"]["size_bytes"] += 1
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "source identity"
        ):
            validator._expected_candidate_binding(source_drift, registry_identity)

    def test_current_producer_identity_mismatch_fails_closed(self) -> None:
        producer: dict[str, object] = {}
        for producer_id, relative in validator.PRODUCER_PATHS.items():
            path = validator.REPOSITORY_ROOT.joinpath(*relative.split("/"))
            data = validator._read_verified(
                path,
                f"test producer {producer_id}",
                maximum=validator.MAX_REPOSITORY_FILE_BYTES,
            )
            producer[producer_id] = _identity(
                relative, size=len(data), digest=hashlib.sha256(data).hexdigest()
            )
        validator._validate_producer(producer)
        tampered = copy.deepcopy(producer)
        tampered["driver"]["sha256"] = "1" * 64
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "hash mismatch"
        ):
            validator._validate_producer(tampered)

    def test_toolchain_rejects_version_and_field_drift(self) -> None:
        executables = {
            name: {
                "invoked_path": validator.TOOL_PATHS[name][0],
                "path": validator.TOOL_PATHS[name][1],
                "sha256": validator.TOOL_IDENTITIES[name][0],
                "size_bytes": validator.TOOL_IDENTITIES[name][1],
                "version": version,
            }
            for name, version in validator.TOOL_VERSIONS.items()
        }
        toolchain = {
            "executables": executables,
            "transitive_host_toolchain_fully_content_addressed": False,
            "transitive_identity_blocker": (
                "Compiler subprograms, system headers/libraries, Python modules used by "
                "Meson, libc, and the kernel are not yet a closed source-build bundle."
            ),
            "versions": dict(validator.TOOL_VERSIONS),
        }
        validator._validate_toolchain(toolchain)
        wrong_version = copy.deepcopy(toolchain)
        wrong_version["versions"]["cmake"] = "cmake version 99"
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "exact contract"
        ):
            validator._validate_toolchain(wrong_version)
        extra_field = copy.deepcopy(toolchain)
        extra_field["executables"]["cmake"]["unbound"] = True
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "unexpected"
        ):
            validator._validate_toolchain(extra_field)
        wrong_hash = copy.deepcopy(toolchain)
        wrong_hash["executables"]["cmake"]["sha256"] = "1" * 64
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "exact contract"
        ):
            validator._validate_toolchain(wrong_hash)
        wrong_size = copy.deepcopy(toolchain)
        wrong_size["executables"]["cmake"]["size_bytes"] += 1
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "exact contract"
        ):
            validator._validate_toolchain(wrong_size)

    def test_command_rejects_network_environment_argument_and_log_path_tampering(self) -> None:
        valid = _valid_command()
        validator._validate_command_contract(valid, "clean-1", 1)
        mutations = []
        network = copy.deepcopy(valid)
        network["network_namespace"] = "host-network"
        mutations.append(network)
        environment = copy.deepcopy(valid)
        environment["environment"]["HOME"] = "/host"
        mutations.append(environment)
        argument = copy.deepcopy(valid)
        argument["argv"].append("https://example.invalid/source")
        mutations.append(argument)
        log_path = copy.deepcopy(valid)
        log_path["stdout"]["path"] = "../outside.log"
        mutations.append(log_path)
        for index, mutation in enumerate(mutations):
            with self.subTest(index=index), self.assertRaises(
                validator.SourceBuildValidationError
            ):
                validator._validate_command_contract(mutation, "clean-1", 1)

    def test_symbol_commands_target_only_copied_inventory_artifacts(self) -> None:
        expected_paths = {
            12: "<SANDBOX_BUILD_ROOT>/artifacts/dav1d-static/libdav1d.a",
            13: "<SANDBOX_BUILD_ROOT>/artifacts/libaom-encode-static/libaom.a",
            14: (
                "<SANDBOX_BUILD_ROOT>/artifacts/"
                "libavif-decoder-backend-only-diagnostic/libavif.a"
            ),
            15: (
                "<SANDBOX_BUILD_ROOT>/artifacts/"
                "libavif-combined-candidate-stack/libavif.a"
            ),
        }
        for sequence, expected_path in expected_paths.items():
            with self.subTest(sequence=sequence):
                command = _valid_command(sequence=sequence)
                self.assertEqual(command["argv"][-1], expected_path)
                validator._validate_command_contract(command, "clean-1", sequence)
                command["argv"][-1] = (
                    "<SANDBOX_BUILD_ROOT>/wrapper-build-pkg-off/libavif/libavif.a"
                )
                with self.assertRaisesRegex(
                    validator.SourceBuildValidationError, "execution envelope"
                ):
                    validator._validate_command_contract(
                        command, "clean-1", sequence
                    )

    def test_raw_observation_logs_are_checked_semantically(self) -> None:
        logs = _valid_observation_logs()
        validator._validate_observation_logs(logs, "test run")
        missing_symbol = copy.deepcopy(logs)
        missing_symbol["symbols-dav1d-static.stdout"] = b""
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "missing"
        ):
            validator._validate_observation_logs(missing_symbol, "test run")
        forbidden_symbol = copy.deepcopy(logs)
        forbidden_symbol["symbols-libaom-encode-static.stdout"] += (
            b"00000000 T aom_codec_av1_dx\n"
        )
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "forbidden_present"
        ):
            validator._validate_observation_logs(forbidden_symbol, "test run")
        dependency = copy.deepcopy(logs)
        dependency["combined-dynamic-inventory.stdout"] += (
            b" 0x1 (NEEDED) Shared library: [libcurl.so.4]\n"
        )
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "dynamic-dependency"
        ):
            validator._validate_observation_logs(dependency, "test run")

        missing_roundtrip = copy.deepcopy(logs)
        missing_roundtrip["combined-runtime-probe.stdout"] = (
            "\n".join(validator.RUNTIME_PROBE_LINES[:-1]) + "\n"
        ).encode()
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "runtime-probe log drifted"
        ):
            validator._validate_observation_logs(missing_roundtrip, "test run")

        for rejected_type in ("U", "W", "V", "w", "v", "A"):
            invalid_type = copy.deepcopy(logs)
            invalid_type["symbols-dav1d-static.stdout"] = (
                f"00000000 {rejected_type} dav1d_get_picture\n"
                "00000000 T dav1d_open\n"
                "00000000 T dav1d_send_data\n"
            ).encode("utf-8")
            with self.subTest(symbol_type=rejected_type), self.assertRaisesRegex(
                validator.SourceBuildValidationError, "invalid nm output"
            ):
                validator._validate_observation_logs(invalid_type, "test run")

        malformed = copy.deepcopy(logs)
        malformed["symbols-dav1d-static.stdout"] += b"not an nm record at all\n"
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "invalid nm output"
        ):
            validator._validate_observation_logs(malformed, "test run")

        forbidden_undefined = copy.deepcopy(logs)
        forbidden_undefined["symbols-libaom-encode-static.stdout"] += (
            b"U aom_codec_av1_dx\n"
        )
        with self.assertRaises(validator.SourceBuildValidationError):
            validator._validate_observation_logs(forbidden_undefined, "test run")

    def test_aggregate_log_budget_fails_before_unbounded_retention(self) -> None:
        budget = validator._LogBudget(maximum=7)
        budget.account({"size_bytes": 4}, "first log")
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "aggregate command logs"
        ):
            budget.account({"size_bytes": 4}, "second log")

    def test_cross_run_comparison_uses_artifact_bytes(self) -> None:
        first = {artifact_id: b"same" for artifact_id in validator.ARTIFACT_ORDER}
        second = dict(first)
        validator._require_cross_run_artifacts(first, second)
        second["libavif-combined-candidate-stack"] = b"different"
        with self.assertRaisesRegex(
            validator.SourceBuildValidationError, "artifact bytes differ"
        ):
            validator._require_cross_run_artifacts(first, second)

    def test_promotion_claim_and_stale_candidate_binding_fail_before_payload_use(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "evidence"
            evidence.mkdir()
            report = _minimal_report_with_current_candidate()
            report["claims"]["candidate_promotion_claim"] = True
            data = validator._canonical_json(report)
            path = evidence / f"source-build-report.{hashlib.sha256(data).hexdigest()}.json"
            path.write_bytes(data)
            with self.assertRaisesRegex(
                validator.SourceBuildValidationError, "non-promotion claims"
            ):
                validator.validate_source_build(path, root)

            stale = _minimal_report_with_current_candidate()
            stale["candidate"]["candidate_record_sha256"] = "1" * 64
            stale_data = validator._canonical_json(stale)
            stale_path = evidence / (
                f"source-build-report.{hashlib.sha256(stale_data).hexdigest()}.json"
            )
            stale_path.write_bytes(stale_data)
            with self.assertRaisesRegex(
                validator.SourceBuildValidationError, "candidate binding"
            ):
                validator.validate_source_build(stale_path, root)

    def test_v3_report_remains_rejected_after_v4_contract_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "evidence"
            evidence.mkdir()
            report = _minimal_report_with_current_candidate()
            report["schema_version"] = 3
            report["report_id"] = "bgd-avif-source-build-linux-x64-v3"
            data = validator._canonical_json(report)
            path = evidence / f"source-build-report.{hashlib.sha256(data).hexdigest()}.json"
            path.write_bytes(data)
            with self.assertRaisesRegex(
                validator.SourceBuildValidationError,
                "report schema or identifier drifted",
            ):
                validator.validate_source_build(path, root)

    def test_compact_synthetic_bundle_exercises_full_positive_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (
                report_path,
                candidate,
                candidate_binding,
                artifact_contracts,
                reproducibility,
            ) = _build_synthetic_bundle(root)
            # Substitute only heavyweight immutable payload identities and the
            # already-unit-tested live candidate derivation. Report/inventory
            # decoding, every path, all file reads, producers, commands, logs,
            # artifact semantics, and cross-run comparison stay on the real path.
            with (
                mock.patch.object(
                    validator,
                    "_load_current_candidate",
                    return_value=(
                        candidate,
                        {
                            "parsed_and_hashed_from_identical_bytes": True,
                            "path": "codecs/candidates.json",
                            "sha256": "8" * 64,
                            "size_bytes": 123,
                        },
                    ),
                ),
                mock.patch.object(
                    validator,
                    "_expected_candidate_binding",
                    return_value=candidate_binding,
                ),
                mock.patch.object(validator, "ARTIFACTS", artifact_contracts),
                mock.patch.object(
                    validator, "REPRODUCIBILITY", reproducibility
                ),
            ):
                summary = validator.validate_source_build(report_path, root)
                probe = (
                    root
                    / "clean-1"
                    / "artifacts"
                    / "combined-runtime-probe"
                    / "codec_probe"
                )
                probe.chmod(0o400)
                with self.assertRaisesRegex(
                    validator.SourceBuildValidationError, "mode mismatch"
                ):
                    validator.validate_source_build(report_path, root)
            self.assertEqual(
                summary,
                {
                    "clean_runs": 2,
                    "commands": 34,
                    "artifacts": 10,
                    "source_snapshots": 3,
                },
            )

    def test_external_bundle_when_explicitly_supplied(self) -> None:
        root_value = os.environ.get("BG_DESTROYER_SOURCE_BUILD_BUNDLE")
        report_value = os.environ.get("BG_DESTROYER_SOURCE_BUILD_REPORT")
        if root_value is None or report_value is None:
            self.skipTest("external source-build evidence was not explicitly supplied")
        summary = validator.validate_source_build(Path(report_value), Path(root_value))
        self.assertEqual(
            summary,
            {
                "clean_runs": 2,
                "commands": 34,
                "artifacts": 10,
                "source_snapshots": 3,
            },
        )


if __name__ == "__main__":
    unittest.main()
