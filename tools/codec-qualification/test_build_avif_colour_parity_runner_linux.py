from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_avif_colour_parity_runner_linux as builder


class AvifColourParityRunnerBuildTests(unittest.TestCase):
    def test_contract_is_explicitly_linux_diagnostic_and_source_bounded(self) -> None:
        self.assertEqual(
            builder.REPORT_ID,
            "bgd-avif-colour-parity-runner-build-linux-x64-v1",
        )
        self.assertEqual(builder.REPORT_SCHEMA_VERSION, 1)
        self.assertEqual(builder.TARGET, "x86_64-unknown-linux-gnu")
        self.assertEqual(len(builder.SOURCE_FILES), 15)
        self.assertIn("tools/codec-probes/avif-colour-parity/src/main.rs", builder.SOURCE_FILES)
        self.assertIn(
            "tools/codec-probes/avif-libavif-aom/native/avif_encode_shim.c",
            builder.SOURCE_FILES,
        )
        self.assertIn(
            "tools/codec-probes/avif-libgav1/native/libgav1_shim.c",
            builder.SOURCE_FILES,
        )
        self.assertNotIn("README.md", builder.SOURCE_FILES)

    def test_producer_identity_binds_the_shared_bounded_command_helper(self) -> None:
        identity = builder.producer_identity()
        self.assertEqual(
            identity["shared_bounded_command_helper"]["path"],
            "tools/codec-qualification/build_libgav1_independent_runner_linux.py",
        )

    def test_arguments_require_all_external_inputs(self) -> None:
        with self.assertRaises(SystemExit):
            builder.parse_arguments([])

    def test_native_environment_is_explicit_and_has_no_ambient_flags(self) -> None:
        environment = builder._native_environment()
        self.assertEqual(environment["CARGO_NET_OFFLINE"], "true")
        self.assertEqual(
            environment["BG_DESTROYER_AVIF_AOM_NATIVE"], "qualification-only"
        )
        self.assertEqual(
            environment["BG_DESTROYER_AVIF_LIBGAV1_NATIVE"], "qualification-only"
        )
        self.assertEqual(
            environment["BG_DESTROYER_AVIF_LIBAVIF_STATIC"],
            str(
                builder.VIRTUAL_CANDIDATE_ROOT
                / "clean-1/artifacts/libavif-combined-candidate-stack/libavif.a"
            ),
        )
        self.assertEqual(
            environment["BG_DESTROYER_AVIF_LIBGAV1_REPORT"],
            str(
                builder.VIRTUAL_LIBGAV1_ROOT
                / "evidence"
                / builder.LIBGAV1_REPORT_NAME
            ),
        )
        for forbidden in ("CC", "CFLAGS", "CPPFLAGS", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"):
            self.assertNotIn(forbidden, environment)

    def test_symbol_inventory_requires_static_native_symbols(self) -> None:
        defined = "\n".join(
            f"00000000 T {symbol}" for symbol in builder.REQUIRED_DEFINED_SYMBOLS
        )
        result = builder._symbol_inventory(defined, "                 U malloc")
        self.assertEqual(
            result["required_defined_symbols"],
            {symbol: True for symbol in builder.REQUIRED_DEFINED_SYMBOLS},
        )
        with self.assertRaisesRegex(builder.BuildError, "required native symbol"):
            builder._symbol_inventory("00000000 T dav1d_open", "")
        with self.assertRaisesRegex(builder.BuildError, "dynamically leaves codec"):
            builder._symbol_inventory(defined, "                 U avifDecoderCreate")

    def test_cross_run_requires_identical_binary_and_inventories(self) -> None:
        run = {
            "harness": {"sha256": "a", "size_bytes": 1, "mode": "0500"},
            "dynamic_inventory": {"needed": ["libc.so.6"]},
            "symbol_inventory": {"required_defined_symbols": {"x": True}},
        }
        result = builder._cross_run_identity([run, run])
        self.assertTrue(result["harness_byte_identical"])
        changed_binary = {**run, "harness": {"sha256": "b", "size_bytes": 1, "mode": "0500"}}
        with self.assertRaisesRegex(builder.BuildError, "did not reproduce"):
            builder._cross_run_identity([run, changed_binary])
        changed_symbols = {**run, "symbol_inventory": {"required_defined_symbols": {"x": False}}}
        with self.assertRaisesRegex(builder.BuildError, "symbol inventories differ"):
            builder._cross_run_identity([run, changed_symbols])

    def test_content_addressed_publication_never_replaces_an_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = builder._write_content_addressed(
                root / "evidence", "record", {"value": 1}, relative_to=root
            )
            path = root / first["path"]
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"value": 1})
            with self.assertRaisesRegex(builder.BuildError, "already exists"):
                builder._write_content_addressed(
                    root / "evidence", "record", {"value": 1}, relative_to=root
                )
            self.assertFalse(list((root / "evidence").glob(".*.tmp")))

    def test_copied_harness_records_a_relative_path_and_exact_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source-harness"
            source.write_bytes(b"test executable\n")
            artifact = builder._copy_artifact(
                source,
                root / "clean-1/artifacts/bg-avif-colour-parity",
                relative_to=root,
            )
            self.assertEqual(
                artifact["path"], "clean-1/artifacts/bg-avif-colour-parity"
            )
            self.assertEqual(artifact["mode"], "0500")

    def test_source_identity_set_is_complete_and_has_no_duplicate_paths(self) -> None:
        self.assertEqual(len(builder.SOURCE_FILES), len(set(builder.SOURCE_FILES)))
        identities = builder._source_identities()
        self.assertEqual([entry["path"] for entry in identities], list(builder.SOURCE_FILES))
        self.assertTrue(all(entry["size_bytes"] > 0 for entry in identities))


if __name__ == "__main__":
    unittest.main()
