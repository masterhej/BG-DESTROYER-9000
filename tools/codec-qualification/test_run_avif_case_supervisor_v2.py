from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_validate_run_v2 import Bundle, _write  # noqa: E402

import codec_v2 as common  # noqa: E402
import run_avif_case_supervisor_v2 as supervisor  # noqa: E402
import validate_runner_build_manifest_v2 as builds  # noqa: E402


REAL_SUPERVISOR_ENV = "BG_DESTROYER_AVIF_CASE_SUPERVISOR"


def _replace_bound_runner(bundle: Bundle, script: bytes) -> Path:
    runner_path = bundle.input_root / "bin/codec-runner"
    runner_path.write_bytes(script)
    runner_path.chmod(0o700)
    binding = {
        "path": "bin/codec-runner",
        "sha256": hashlib.sha256(script).hexdigest(),
        "size_bytes": len(script),
    }
    bundle.runner_binding = binding
    bundle.build_manifest["runner"] = binding
    bundle.build_manifest["manifest_sha256"] = builds.manifest_sha256(
        bundle.build_manifest
    )
    bundle.build_binding = _write(
        bundle.input_root,
        "build/runner-build-manifest.json",
        common.canonical_bytes(bundle.build_manifest),
    )
    bundle.descriptor["producer"]["runner"] = binding
    bundle.descriptor["producer"]["runner_build_manifest"] = bundle.build_binding
    bundle.descriptor_bytes = common.canonical_bytes(bundle.descriptor)
    bundle.descriptor_binding = _write(
        bundle.input_root, "run/run-descriptor.json", bundle.descriptor_bytes
    )
    return bundle.input_root / binding["path"]


class AvifCaseSupervisorV2Tests(unittest.TestCase):
    def test_launcher_uses_only_descriptor_bound_runner_and_fixture_handles(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            capture = Path(directory) / "captured-fixture.bin"
            arguments = Path(directory) / "captured-arguments.txt"
            script = (
                b"#!/bin/sh\n"
                b"set -eu\n"
                + f"printf '%s\\n' \"$@\" > '{arguments}'\n".encode()
                + f"/bin/cat > '{capture}'\n".encode()
                + b"printf 'validated-worker-response'\n"
            )
            _replace_bound_runner(bundle, script)

            output = io.BytesIO()
            supervisor.run_case(
                descriptor=bundle.input_root / "run/run-descriptor.json",
                input_root=bundle.input_root,
                case_id="rejected-quality",
                output=output,
            )

            self.assertEqual(output.getvalue(), b"validated-worker-response")
            self.assertEqual(capture.read_bytes(), bundle.source_rgba)
            self.assertEqual(
                arguments.read_text().splitlines(),
                [
                    "--encode",
                    "--input-length",
                    "16",
                    "--timeout-ms",
                    "30000",
                    "--address-space-limit",
                    "536870912",
                    "--width",
                    "2",
                    "--height",
                    "2",
                    "--color-quality",
                    "0",
                    "--alpha-quality",
                    "100",
                    "--bit-depth",
                    "8",
                    "--chroma",
                    "yuv444",
                    "--range",
                    "full",
                    "--alpha-mode",
                    "straight-unassociated-dirty",
                    "--speed",
                    "10",
                    "--worker-limit",
                    "1",
                    "--metadata-policy",
                    "strip",
                ],
            )

    def test_launcher_rejects_unknown_case_before_any_runner_executes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            _replace_bound_runner(bundle, b"#!/bin/sh\nexit 99\n")
            with self.assertRaisesRegex(common.CodecV2Error, "not bound"):
                supervisor.run_case(
                    descriptor=bundle.input_root / "run/run-descriptor.json",
                    input_root=bundle.input_root,
                    case_id="not-a-case",
                    output=io.BytesIO(),
                )

    def test_launcher_revalidates_fixture_bytes_before_runner_executes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            _replace_bound_runner(bundle, b"#!/bin/sh\nexit 99\n")
            source = bundle.fixture_root / "planes/source.rgba"
            source.write_bytes(b"changed")
            with self.assertRaises(common.CodecV2Error):
                supervisor.run_case(
                    descriptor=bundle.input_root / "run/run-descriptor.json",
                    input_root=bundle.input_root,
                    case_id="rejected-quality",
                    output=io.BytesIO(),
                )

    @unittest.skipUnless(
        os.environ.get(REAL_SUPERVISOR_ENV),
        "set BG_DESTROYER_AVIF_CASE_SUPERVISOR to a guarded native supervisor binary",
    )
    def test_real_guarded_supervisor_executes_the_descriptor_bound_rejection_case(
        self,
    ) -> None:
        supervisor_binary = Path(os.environ[REAL_SUPERVISOR_ENV])
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            _replace_bound_runner(bundle, supervisor_binary.read_bytes())
            runner = bundle.input_root / "bin/codec-runner"
            runner.chmod(0o700)
            output = io.BytesIO()
            supervisor.run_case(
                descriptor=bundle.input_root / "run/run-descriptor.json",
                input_root=bundle.input_root,
                case_id="rejected-quality",
                output=output,
            )
            self.assertTrue(output.getvalue().startswith(b"BGDCWRES"))
            self.assertIn(b"quality-out-of-range", output.getvalue())


if __name__ == "__main__":
    unittest.main()
