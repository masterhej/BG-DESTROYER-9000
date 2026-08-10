from __future__ import annotations

import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_avif_linux as builder


class AvifNativeLinuxBuilderTests(unittest.TestCase):
    def test_arguments_require_every_explicit_path(self) -> None:
        with self.assertRaises(SystemExit):
            builder.parse_arguments([])

    def test_tool_identity_requires_exact_versions_and_key_set(self) -> None:
        observed = {name: expected for name, (_, expected) in builder.TOOL_SPECS.items()}
        observed["python"] = builder.EXPECTED_PYTHON
        builder.validate_tool_observations(observed)

        wrong = dict(observed)
        wrong["cmake"] = "cmake version 4.4.3"
        with self.assertRaisesRegex(builder.BuildError, "tool version mismatch"):
            builder.validate_tool_observations(wrong)

        missing = dict(observed)
        del missing["ninja"]
        with self.assertRaisesRegex(builder.BuildError, "tool identity key mismatch"):
            builder.validate_tool_observations(missing)

    def test_producer_identity_binds_validator_and_verified_reader(self) -> None:
        self.assertEqual(
            builder.SOURCE_BUILD_REPORT_ID,
            "bgd-avif-source-build-linux-x64-v4",
        )
        self.assertEqual(builder.SOURCE_BUILD_REPORT_SCHEMA_VERSION, 4)
        self.assertEqual(builder.NATIVE_INVENTORY_ID, "bgd-avif-native-linux-x64-v3")
        self.assertEqual(builder.NATIVE_INVENTORY_SCHEMA_VERSION, 3)
        producer = builder.producer_identity()
        self.assertEqual(
            set(producer),
            {
                "driver",
                "registry_validator",
                "verified_file_reader",
                "wrapper_cmake",
                "wrapper_probe",
            },
        )
        self.assertEqual(
            producer["registry_validator"]["sha256"],
            builder.sha256_file(builder.REGISTRY_VALIDATOR_PATH),
        )
        self.assertEqual(
            producer["verified_file_reader"]["sha256"],
            builder.sha256_file(builder.VERIFIED_FILES_PATH),
        )

    def test_archive_path_rejects_relative_symlink_size_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "source.tar.gz"
            archive.write_bytes(b"abcd")
            spec = builder.ArchiveSpec("test", "1.0.0", "0" * 64, 4, "source")

            with self.assertRaisesRegex(builder.BuildError, "absolute"):
                builder.validate_archive_path("source.tar.gz", spec)

            symlink = root / "source-link.tar.gz"
            symlink.symlink_to(archive)
            with self.assertRaisesRegex(builder.BuildError, "symlinked"):
                builder.validate_archive_path(str(symlink), spec)

            wrong_size = builder.ArchiveSpec("test", "1.0.0", "0" * 64, 5, "source")
            with self.assertRaisesRegex(builder.BuildError, "size mismatch"):
                builder.validate_archive_path(str(archive), wrong_size)

            with self.assertRaisesRegex(builder.BuildError, "SHA-256 mismatch"):
                builder.validate_archive_path(str(archive), spec)

    def test_archive_hash_accepts_exact_regular_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "source.tar.gz"
            archive.write_bytes(b"exact")
            spec = builder.ArchiveSpec(
                "test",
                "1.0.0",
                builder.sha256_file(archive),
                archive.stat().st_size,
                "source",
            )
            path, identity = builder.validate_archive_path(str(archive), spec)
            self.assertEqual(path, archive)
            self.assertEqual(identity["sha256"], spec.sha256)

    def test_archive_path_rejects_repository_contained_input(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory)
            archive = repository / "source.tar.gz"
            archive.write_bytes(b"exact")
            spec = builder.ArchiveSpec(
                "test",
                "1.0.0",
                builder.sha256_file(archive),
                archive.stat().st_size,
                "source",
            )
            with mock.patch.object(builder, "REPOSITORY_ROOT", repository):
                with self.assertRaisesRegex(builder.BuildError, "outside the repository"):
                    builder.validate_archive_path(str(archive), spec)

    def test_snapshot_rejects_archive_replaced_after_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "source.tar.gz"
            archive.write_bytes(b"original")
            spec = builder.ArchiveSpec(
                "test",
                "1.0.0",
                builder.sha256_file(archive),
                archive.stat().st_size,
                "source",
            )
            builder.validate_archive_path(str(archive), spec)
            replacement = root / "replacement"
            replacement.write_bytes(b"tampered")
            replacement.replace(archive)
            output_root = root / "output"
            output_root.mkdir()
            with self.assertRaisesRegex(builder.BuildError, "SHA-256 mismatch"):
                builder.snapshot_verified_archive(archive, output_root, spec)

    def test_snapshot_is_fsynced_bound_input_for_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "source.tar"
            with tarfile.open(archive, "w") as bundle:
                directory_info = tarfile.TarInfo("source")
                directory_info.type = tarfile.DIRTYPE
                bundle.addfile(directory_info)
                data = b"payload"
                file_info = tarfile.TarInfo("source/file.txt")
                file_info.size = len(data)
                bundle.addfile(file_info, io.BytesIO(data))
            spec = builder.ArchiveSpec(
                "test",
                "1.0.0",
                builder.sha256_file(archive),
                archive.stat().st_size,
                "source",
            )
            output_root = root / "output"
            output_root.mkdir()
            snapshot, identity = builder.snapshot_verified_archive(
                archive, output_root, spec
            )
            self.assertTrue(identity["fsynced_no_follow_snapshot"])
            self.assertEqual(identity["path"], snapshot.relative_to(output_root).as_posix())
            extracted = builder.extract_verified_archive(
                snapshot, output_root / "extracted", spec
            )
            self.assertEqual((extracted / "file.txt").read_bytes(), b"payload")

    def test_candidate_binding_hashes_the_exact_bytes_it_parses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            registry_path = Path(directory) / "candidates.json"
            original_bytes = builder.REGISTRY_PATH.read_bytes()
            registry_path.write_bytes(original_bytes)
            original_decode = builder.validate_registry.decode_registry

            def mutate_after_snapshot(data: bytes, *, evidence_root: Path):
                registry_path.write_bytes(b"changed after the bound snapshot\n")
                return original_decode(data, evidence_root=evidence_root)

            with mock.patch.object(builder, "REGISTRY_PATH", registry_path), mock.patch.object(
                builder.validate_registry,
                "decode_registry",
                side_effect=mutate_after_snapshot,
            ):
                binding = builder.load_candidate_binding()

            self.assertEqual(
                binding["registry"]["sha256"],
                builder.hashlib.sha256(original_bytes).hexdigest(),
            )
            self.assertEqual(binding["registry"]["size_bytes"], len(original_bytes))
            self.assertTrue(
                binding["registry"]["parsed_and_hashed_from_identical_bytes"]
            )
            self.assertNotEqual(
                binding["registry"]["sha256"],
                builder.sha256_file(registry_path),
            )

    def test_candidate_binding_separates_required_and_effective_options(self) -> None:
        binding = builder.load_candidate_binding()
        self.assertNotIn("registry_declared_build_options", binding)
        self.assertNotIn("registry_options_are_complete_linux_x64_toolchain_lock", binding)
        required = binding["candidate_required_build_options"]
        effective = binding["linux_x64_complete_effective_build_options"]
        deltas = binding[
            "linux_x64_effective_option_delta_from_candidate_requirements"
        ]
        self.assertTrue(
            binding[
                "linux_x64_combined_candidate_required_build_options_covered"
            ]
        )
        self.assertFalse(
            binding[
                "linux_x64_decoder_backend_only_candidate_required_build_options_covered"
            ]
        )
        for component_id in ("dav1d", "libaom", "libavif"):
            with self.subTest(component_id=component_id):
                self.assertTrue(set(required[component_id]).issubset(effective[component_id]))
                self.assertEqual(
                    set(effective[component_id]) - set(required[component_id]),
                    set(deltas[component_id]),
                )
                self.assertEqual(
                    binding["candidate_required_build_options_sha256"][component_id],
                    builder._options_digest(
                        builder.REQUIRED_BUILD_OPTIONS_CONTRACT,
                        required[component_id],
                    ),
                )
                self.assertEqual(
                    binding[
                        "linux_x64_complete_effective_build_options_sha256"
                    ][component_id],
                    builder._options_digest(
                        builder.EFFECTIVE_BUILD_OPTIONS_CONTRACT,
                        effective[component_id],
                    ),
                )

    def test_symbol_contract_requires_defined_text_and_rejects_any_defined_forbidden(self) -> None:
        symbols = builder._defined_symbol_types(
            "00000000 U required\n00000010 T required\n00000020 B forbidden\n"
        )
        self.assertEqual(symbols["required"], {"T"})
        self.assertEqual(symbols["forbidden"], {"B"})
        with self.assertRaisesRegex(builder.BuildError, "forbidden=\\['forbidden'\\]"):
            builder._require_symbols(
                "synthetic",
                symbols,
                required={"required"},
                forbidden={"forbidden"},
            )
        with self.assertRaisesRegex(builder.BuildError, "missing=\\['undefined_only'\\]"):
            builder._require_symbols(
                "synthetic",
                builder._defined_symbol_types("00000000 U undefined_only\n"),
                required={"undefined_only"},
                forbidden=set(),
            )

    def test_cross_run_identity_binds_the_runtime_probe_executable(self) -> None:
        artifacts = [
            {
                "artifact_id": artifact_id,
                "sha256": str(index + 1) * 64,
                "size_bytes": index + 1,
                "scope": "combined-candidate-runtime-probe"
                if artifact_id == builder.RUNTIME_PROBE_ARTIFACT_ID
                else "combined-candidate-native-stack",
            }
            for index, artifact_id in enumerate(
                sorted((*builder.EXPECTED_ARTIFACTS, builder.RUNTIME_PROBE_ARTIFACT_ID))
            )
        ]
        reproducibility = builder._cross_run_identity(
            [{"artifacts": artifacts}, {"artifacts": [dict(item) for item in artifacts]}]
        )
        self.assertTrue(reproducibility["runtime_probe_executable_bound"])
        self.assertEqual(
            reproducibility["runtime_probe_identity"],
            next(
                (
                    item["sha256"],
                    item["size_bytes"],
                    item["scope"],
                )
                for item in artifacts
                if item["artifact_id"] == builder.RUNTIME_PROBE_ARTIFACT_ID
            ),
        )
        self.assertTrue(reproducibility["runtime_probe_roundtrip_succeeded"])
        self.assertEqual(
            reproducibility["runtime_probe_roundtrip_contract"],
            builder.RUNTIME_PROBE_ROUNDTRIP_CONTRACT,
        )

    def test_runtime_probe_source_forces_bounded_memory_roundtrip(self) -> None:
        source = (builder.WRAPPER_ROOT / "probe.c").read_text(encoding="utf-8")
        for contract_fragment in (
            "encoder->codecChoice = AVIF_CODEC_CHOICE_AOM;",
            "avifEncoderWrite(encoder, source, &encoded)",
            "encoded.size > PROBE_MAX_ENCODED_BYTES",
            "decoder->codecChoice = AVIF_CODEC_CHOICE_DAV1D;",
            "avifDecoderReadMemory(decoder, decoded, encoded.data, encoded.size)",
            "roundtrip=fixed-rgba8-2x2-aom-encode-dav1d-decode-ok",
        ):
            with self.subTest(contract_fragment=contract_fragment):
                self.assertIn(contract_fragment, source)
        self.assertNotIn("avifDecoderReadFile", source)

    def test_output_root_rejects_relative_nonempty_symlink_and_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(builder.BuildError, "absolute"):
                builder.prepare_output_root("relative-output")

            nonempty = root / "nonempty"
            nonempty.mkdir()
            (nonempty / "keep.txt").write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(builder.BuildError, "must be empty"):
                builder.prepare_output_root(str(nonempty))

            real = root / "real"
            real.mkdir()
            linked = root / "linked"
            linked.symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(builder.BuildError, "symlinked"):
                builder.prepare_output_root(str(linked))

            repository_output = builder.REPOSITORY_ROOT / "qualification-output"
            with self.assertRaisesRegex(builder.BuildError, "outside the repository"):
                builder.prepare_output_root(str(repository_output))

    def test_output_root_accepts_new_or_existing_empty_external_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "existing"
            existing.mkdir()
            self.assertEqual(builder.prepare_output_root(str(existing)), existing)
            new = root / "new"
            self.assertEqual(builder.prepare_output_root(str(new)), new)
            self.assertTrue(new.is_dir())

    def test_offline_runner_clears_hostile_ambient_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_root = Path(directory)
            run_root = output_root / "clean-1"
            run_root.mkdir()
            runner = builder.OfflineRunner(output_root, run_root)
            completed = mock.Mock(returncode=0)
            hostile = {
                "CFLAGS": "-include /hostile/header.h",
                "CMAKE_PREFIX_PATH": "/hostile/cmake",
                "LD_LIBRARY_PATH": "/hostile/lib",
                "PKG_CONFIG_PATH": "/hostile/pkgconfig",
            }
            with mock.patch.dict(os.environ, hostile, clear=False), mock.patch.object(
                runner, "_run_bounded_process", return_value=completed.returncode
            ) as run:
                runner.run("environment-check", ("/usr/bin/true",), cwd=run_root)
            command = run.call_args.args[1]
            self.assertIn("--clearenv", command)
            joined = "\n".join(command)
            for value in hostile.values():
                self.assertNotIn(value, joined)
            self.assertEqual(
                run.call_args.kwargs["host_environment"],
                {"LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin"},
            )
            self.assertIn(str(builder.SANDBOX_BUILD_ROOT), command)

    def test_offline_runner_kills_a_command_before_one_log_exceeds_its_cap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_root = Path(directory)
            run_root = output_root / "clean-1"
            run_root.mkdir()
            runner = builder.OfflineRunner(output_root, run_root)
            direct = [
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import os; os.write(1, b'x' * 4096)",
            ]
            with mock.patch.object(
                runner,
                "sandbox_command",
                return_value=(direct, direct, str(run_root), {}),
            ), mock.patch.object(builder, "MAX_COMMAND_LOG_BYTES", 64):
                with self.assertRaisesRegex(builder.BuildError, "stdout exceeded 64 bytes"):
                    runner.run("log-overflow", ("ignored",), cwd=run_root)
            stdout_log = run_root / "logs" / "01-log-overflow.stdout.log"
            self.assertLessEqual(stdout_log.stat().st_size, 64)

    def test_offline_runner_enforces_one_aggregate_budget_across_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_root = Path(directory)
            run_root = output_root / "clean-1"
            run_root.mkdir()
            budget = builder._CommandLogBudget(maximum=80)
            runner = builder.OfflineRunner(output_root, run_root, budget)
            first = [
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import os; os.write(1, b'a' * 48)",
            ]
            second = [
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import os; os.write(1, b'b' * 48)",
            ]
            with mock.patch.object(
                runner,
                "sandbox_command",
                side_effect=(
                    (first, first, str(run_root), {}),
                    (second, second, str(run_root), {}),
                ),
            ), mock.patch.object(builder, "MAX_COMMAND_LOG_BYTES", 64):
                self.assertEqual(
                    runner.run("first-log", ("ignored",), cwd=run_root),
                    "a" * 48,
                )
                with self.assertRaisesRegex(builder.BuildError, "aggregate 80-byte"):
                    runner.run("second-log", ("ignored",), cwd=run_root)
            self.assertEqual(budget.total, 48)
            self.assertLessEqual(
                (run_root / "logs" / "02-second-log.stdout.log").stat().st_size,
                32,
            )

    def test_safe_tar_validation_rejects_traversal_and_links(self) -> None:
        spec = builder.ArchiveSpec("test", "1.0.0", "0" * 64, 1, "source")
        traversal = tarfile.TarInfo("source/../escape")
        traversal.size = 0
        with self.assertRaisesRegex(builder.BuildError, "unsafe path"):
            builder._validate_tar_members([traversal], spec)

        link = tarfile.TarInfo("source/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        with self.assertRaisesRegex(builder.BuildError, "unsupported member type"):
            builder._validate_tar_members([link], spec)

    def test_extractor_accepts_regular_single_root_archive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "source.tar"
            with tarfile.open(archive, "w") as bundle:
                directory_info = tarfile.TarInfo("source")
                directory_info.type = tarfile.DIRTYPE
                bundle.addfile(directory_info)
                data = b"payload"
                file_info = tarfile.TarInfo("source/file.txt")
                file_info.size = len(data)
                bundle.addfile(file_info, io.BytesIO(data))
            spec = builder.ArchiveSpec(
                "test", "1.0.0", builder.sha256_file(archive), archive.stat().st_size, "source"
            )
            extracted = builder.extract_verified_archive(archive, root / "out", spec)
            self.assertEqual((extracted / "file.txt").read_bytes(), b"payload")

    def test_probe_tool_versions_rejects_non_linux_host_without_running(self) -> None:
        with mock.patch.object(builder.platform, "system", return_value="Darwin"):
            runner = mock.Mock()
            with self.assertRaisesRegex(builder.BuildError, "Linux x86_64"):
                builder.probe_tool_versions(runner)
            runner.assert_not_called()


if __name__ == "__main__":
    unittest.main()
