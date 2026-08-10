from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_libgav1_independent_runner_linux as builder


class Libgav1IndependentRunnerBuildTests(unittest.TestCase):
    def test_contract_is_explicitly_linux_diagnostic_and_source_bounded(self) -> None:
        self.assertEqual(builder.REPORT_ID, "bgd-libgav1-independent-runner-build-linux-x64-v1")
        self.assertEqual(builder.REPORT_SCHEMA_VERSION, 1)
        self.assertEqual(builder.TARGET, "x86_64-unknown-linux-gnu")
        self.assertEqual(len(builder.RUNNER_SOURCES), 7)
        self.assertIn("src/main.rs", builder.RUNNER_SOURCES)
        self.assertNotIn("README.md", builder.RUNNER_SOURCES)
        self.assertEqual(builder.VIRTUAL_RUN_ROOT, Path("/tmp/bg-avif-libgav1-independent-runner"))

    def test_arguments_require_all_external_inputs(self) -> None:
        with self.assertRaises(SystemExit):
            builder.parse_arguments([])

    def test_native_environment_is_explicit_and_does_not_allow_flags(self) -> None:
        environment = builder._native_env()
        self.assertEqual(environment["CARGO_NET_OFFLINE"], "true")
        self.assertEqual(environment["BG_DESTROYER_AVIF_LIBGAV1_NATIVE"], "qualification-only")
        self.assertEqual(environment["BG_DESTROYER_AVIF_LIBGAV1_REPORT"], str(builder.VIRTUAL_NATIVE_ROOT / "evidence" / builder.SOURCE_REPORT_NAME))
        self.assertNotIn("RUSTFLAGS", environment)
        self.assertNotIn("CC", environment)
        self.assertNotIn("CARGO_ENCODED_RUSTFLAGS", environment)

    def test_vendor_validation_rehashes_every_checked_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vendor = root / "vendor"
            package = vendor / "crate-a-1.0.0"
            package.mkdir(parents=True)
            payload = b"locked package source\n"
            source = package / "src.rs"
            source.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            (package / ".cargo-checksum.json").write_text(
                json.dumps({"$comment": "This file only protects against accidental modifications. It is not a security mechanism and does not protect against malicious changes.", "files": {"src.rs": digest}, "package": "a" * 64}),
                encoding="utf-8",
            )
            with mock.patch.object(
                builder,
                "_lock_registry_packages",
                return_value={"crate-a-1.0.0": {"name": "crate-a", "version": "1.0.0", "checksum": "a" * 64}},
            ):
                result = builder.validate_vendor_tree(vendor, root / "Cargo.lock")
            self.assertEqual(result[0]["tree_sha256"], hashlib.sha256(builder._canonical_json([{"path": "src.rs", "sha256": digest, "size_bytes": len(payload)}])).hexdigest())
            source.write_bytes(b"modified")
            with mock.patch.object(
                builder,
                "_lock_registry_packages",
                return_value={"crate-a-1.0.0": {"name": "crate-a", "version": "1.0.0", "checksum": "a" * 64}},
            ):
                with self.assertRaisesRegex(builder.BuildError, "hash/size mismatch"):
                    builder.validate_vendor_tree(vendor, root / "Cargo.lock")

    def test_dynamic_inventory_rejects_path_and_codec_drift(self) -> None:
        good = " 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]\n"
        self.assertEqual(builder._dynamic_inventory(good, "linux-vdso" )["needed"], ["libc.so.6"])
        with self.assertRaisesRegex(builder.BuildError, "RPATH"):
            builder._dynamic_inventory(good + "(RPATH)", "")
        with self.assertRaisesRegex(builder.BuildError, "forbidden"):
            builder._dynamic_inventory(good, "libdav1d.so")

    def test_cross_run_requires_exact_binary_and_inventory_reproduction(self) -> None:
        run = {
            "runner": {"sha256": "a", "size_bytes": 1},
            "dynamic_inventory": {"needed": ["libc.so.6"]},
        }
        self.assertTrue(builder._cross_run_identity([run, run])["runner_byte_identical"])
        changed = {**run, "runner": {"sha256": "b", "size_bytes": 1}}
        with self.assertRaisesRegex(builder.BuildError, "did not reproduce"):
            builder._cross_run_identity([run, changed])


if __name__ == "__main__":
    unittest.main()
