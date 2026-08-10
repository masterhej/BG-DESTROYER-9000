from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_avif_colour_parity as parity


RESULT = {
    "contract": "bgd-avif-colour-parity-exhaustive-v1",
    "dimensions": [4096, 4096],
    "tuples": 16_777_216,
    "candidate_rgb_sha256": "c" * 64,
    "independent_rgb_sha256": parity.INDEPENDENT_SHA256,
    "maximum_channel_delta": 1,
    "first_maximum": [20, 78, 178, 1, 1, 2],
    "tie_behavior": [[0, 0, 0, 0], [474, 25, 449, 0], [17_408, 0, 17_408, 0]],
}


class AvifColourParityTests(unittest.TestCase):
    @staticmethod
    def _runner_build_report(root: Path) -> tuple[dict[str, object], dict[str, object]]:
        artifacts: list[dict[str, object]] = []
        for run_id in ("clean-1", "clean-2"):
            harness = root / run_id / "artifacts" / parity.runner_build.HARNESS_BINARY
            harness.parent.mkdir(parents=True)
            harness.write_bytes(b"sealed harness bytes\n")
            harness.chmod(0o500)
            identity = parity._file_identity(harness, relative_to=root)
            artifacts.append({**identity, "mode": "0500"})
        dynamic = {
            "rpath_or_runpath": False,
            "needed": ["libc.so.6"],
            "forbidden_dynamic_codec_tokens": [],
        }
        symbols = {
            "required_defined_symbols": {
                symbol: True for symbol in parity.runner_build.REQUIRED_DEFINED_SYMBOLS
            },
            "forbidden_dynamic_codec_tokens": [],
        }
        runs: list[dict[str, object]] = []
        for index, run_id in enumerate(("clean-1", "clean-2")):
            runs.append(
                {
                    "run_id": run_id,
                    "fresh_source_copy": True,
                    "commands": [{"label": value} for value in range(6)],
                    "harness": artifacts[index],
                    "dynamic_inventory": dynamic,
                    "symbol_inventory": symbols,
                    "candidate_input_before": {},
                    "candidate_input_after": {},
                    "libgav1_input_before": {},
                    "libgav1_input_after": {},
                }
            )
        producer = {"driver": {"path": "driver", "sha256": "d" * 64, "size_bytes": 1}}
        sources = [{"path": "source", "sha256": "s" * 64, "size_bytes": 1}]
        report: dict[str, object] = {
            "schema_version": 1,
            "report_id": parity.RUNNER_BUILD_REPORT_ID,
            "qualification_only": True,
            "promotion_eligible": False,
            "target": parity.runner_build.TARGET,
            "profile": "release",
            "producer": producer,
            "runner_source_files": sources,
            "candidate_source_build": {"report": {}, "artifacts": {}, "headers": {}},
            "libgav1_source_build": {
                "root_recorded": False,
                "report": {},
                "static_archive": {},
                "public_headers": [],
            },
            "vendoring": {"command": {}, "packages": []},
            "toolchain": {
                name: {}
                for name in (
                    "cargo",
                    "rustc",
                    "gcc",
                    "cxx",
                    "ar",
                    "ranlib",
                    "readelf",
                    "ldd",
                    "bubblewrap",
                    "setpriv",
                )
            },
            "sandbox": {
                "network_access": "forbidden-by-bubblewrap-unshare-net",
                "no_new_privs": True,
                "ambient_environment_cleared": True,
                "host_root_read_only_visible": True,
                "virtual_output_root": "/tmp/output",
                "virtual_run_root": "/tmp/run",
                "virtual_candidate_root": "/opt/candidate",
                "virtual_libgav1_root": "/opt/libgav1",
                "virtual_vendor_root": "/opt/vendor",
                "virtual_toolchain_root": "/opt/toolchain",
            },
            "recipe": {"source_date_epoch": 0},
            "runs": runs,
            "command_log_budget_bytes": parity.runner_build.common.MAX_TOTAL_LOG_BYTES,
            "command_log_bytes": 1,
            "reproducibility": {
                "two_clean_runs": True,
                "harness_byte_identical": True,
                "dynamic_inventory_identical": True,
                "symbol_inventory_identical": True,
                "path_independent_reproducibility": False,
            },
            "claims": {
                "same_host_linux_x64_diagnostic_only": True,
                "locked_vendored_rust_sources_rehashed": True,
                "sealed_candidate_and_libgav1_inputs_rechecked": True,
                "transitive_toolchain_closed": False,
                "isolated_host_filesystem_proven": False,
                "fixture_or_receipt_exists": False,
                "release_or_promotion_claim": False,
            },
        }
        return report, {"producer": producer, "sources": sources}

    def _write_runner_build_report(self, root: Path) -> tuple[dict[str, object], dict[str, object]]:
        report, expected = self._runner_build_report(root)
        data = parity._canonical_json(report)
        digest = parity.hashlib.sha256(data).hexdigest()
        evidence = root / "evidence"
        evidence.mkdir()
        (evidence / f"{parity.RUNNER_BUILD_REPORT_PREFIX}.{digest}.json").write_bytes(data)
        return report, expected

    def test_result_requires_exact_canonical_contract_and_reviewed_delta(self) -> None:
        data = parity._canonical_json(RESULT)
        self.assertEqual(parity._validate_result(data), RESULT)
        with self.assertRaisesRegex(parity.ParityError, "canonical"):
            parity._validate_result(data.rstrip(b"\n"))

        changed = dict(RESULT)
        changed["maximum_channel_delta"] = 2
        with self.assertRaisesRegex(parity.ParityError, "outside the reviewed bound"):
            parity._validate_result(parity._canonical_json(changed))

    def test_result_rejects_independent_mapping_or_tie_drift(self) -> None:
        changed = dict(RESULT)
        changed["independent_rgb_sha256"] = "0" * 64
        with self.assertRaisesRegex(parity.ParityError, "mapping identity drifted"):
            parity._validate_result(parity._canonical_json(changed))

        changed = dict(RESULT)
        changed["tie_behavior"] = [[1, 0, 0, 0], *RESULT["tie_behavior"][1:]]
        with self.assertRaisesRegex(parity.ParityError, "do not balance"):
            parity._validate_result(parity._canonical_json(changed))

    def test_output_rejects_overlap_with_external_runner_build(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            runner_build = base / "runner-build"
            runner_build.mkdir()
            with mock.patch.object(parity, "REPOSITORY_ROOT", base / "repository"):
                with self.assertRaisesRegex(parity.ParityError, "external input"):
                    parity._prepare_output(
                        str(runner_build), external_inputs=(runner_build,)
                    )

    def test_cli_rejects_the_retired_arbitrary_harness_option(self) -> None:
        with self.assertRaises(SystemExit):
            parity.main(["--harness", "/tmp/harness", "--output-root", "/tmp/output"])

    def test_dynamic_inventory_rejects_paths_and_codec_dependencies(self) -> None:
        dynamic = " 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]\n"
        with tempfile.TemporaryDirectory() as root:
            harness = Path(root) / "harness"
            harness.write_bytes(b"binary")
            harness.chmod(0o700)
            tool = {"path": "/usr/bin/readelf", "sha256": "r", "size_bytes": 1}
            with mock.patch.object(parity, "_executable_identity", return_value=tool), mock.patch.object(parity, "_bounded_command", return_value=dynamic.encode()):
                self.assertEqual(parity._dynamic_inventory(harness)["needed"], ["libc.so.6"])
            with mock.patch.object(parity, "_executable_identity", return_value=tool), mock.patch.object(parity, "_bounded_command", return_value=(dynamic + "(RUNPATH)\n").encode()):
                with self.assertRaisesRegex(parity.ParityError, "RPATH"):
                    parity._dynamic_inventory(harness)
            with mock.patch.object(parity, "_executable_identity", return_value=tool), mock.patch.object(parity, "_bounded_command", return_value=(dynamic + " 0x0000000000000001 (NEEDED)             Shared library: [libgav1.so]\n").encode()):
                with self.assertRaisesRegex(parity.ParityError, "forbidden codec"):
                    parity._dynamic_inventory(harness)

    def test_runner_build_record_binds_both_clean_artifacts_and_current_sources(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report, expected = self._write_runner_build_report(root)
            with mock.patch.object(
                parity.runner_build,
                "producer_identity",
                return_value=expected["producer"],
            ), mock.patch.object(
                parity.runner_build,
                "_source_identities",
                return_value=expected["sources"],
            ):
                binding = parity._validate_runner_build_root(str(root))
            self.assertEqual(binding["selected_run"], "clean-1")
            self.assertEqual(binding["harness"], report["runs"][0]["harness"])
            self.assertEqual(binding["harness_path"].name, parity.runner_build.HARNESS_BINARY)

    def test_runner_build_record_rejects_artifact_and_producer_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, expected = self._write_runner_build_report(root)
            patches = (
                mock.patch.object(
                    parity.runner_build,
                    "producer_identity",
                    return_value=expected["producer"],
                ),
                mock.patch.object(
                    parity.runner_build,
                    "_source_identities",
                    return_value=expected["sources"],
                ),
            )
            with patches[0], patches[1]:
                parity._validate_runner_build_root(str(root))
            with mock.patch.object(
                parity.runner_build,
                "producer_identity",
                return_value={"different": True},
            ), mock.patch.object(
                parity.runner_build,
                "_source_identities",
                return_value=expected["sources"],
            ), self.assertRaisesRegex(parity.ParityError, "producer source identity"):
                parity._validate_runner_build_root(str(root))
            artifact = root / "clean-1/artifacts" / parity.runner_build.HARNESS_BINARY
            artifact.chmod(0o700)
            artifact.write_bytes(b"tampered harness bytes\n")
            artifact.chmod(0o500)
            with patches[0], patches[1], self.assertRaisesRegex(
                parity.ParityError, "harness identity drifted"
            ):
                parity._validate_runner_build_root(str(root))

    def test_symbol_inventory_requires_recorded_static_symbols(self) -> None:
        defined = "\n".join(
            f"00000000 T {symbol}" for symbol in parity.runner_build.REQUIRED_DEFINED_SYMBOLS
        )
        tool = {"path": "/usr/bin/nm", "sha256": "n", "size_bytes": 1}
        with tempfile.TemporaryDirectory() as directory:
            harness = Path(directory) / "harness"
            harness.write_bytes(b"binary")
            harness.chmod(0o500)
            with mock.patch.object(parity, "_executable_identity", return_value=tool), mock.patch.object(
                parity, "_bounded_command", side_effect=[defined.encode(), b"                 U malloc\n"]
            ):
                inventory = parity._symbol_inventory(harness)
            self.assertEqual(
                inventory["required_defined_symbols"],
                {symbol: True for symbol in parity.runner_build.REQUIRED_DEFINED_SYMBOLS},
            )


if __name__ == "__main__":
    unittest.main()
