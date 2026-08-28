from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_run_avif_case_supervisor_v2 import _replace_bound_runner  # noqa: E402
from test_validate_run_v2 import Bundle, _write  # noqa: E402

import codec_v2 as common  # noqa: E402
import run_avif_independent_join_v2 as join  # noqa: E402
import validate_fixture_manifest_v2 as fixtures  # noqa: E402
import validate_independent_decode_receipt_v2 as receipts  # noqa: E402
import validate_run_v2 as runs  # noqa: E402


def _replace_bound_independent_decoder(bundle: Bundle, script: bytes) -> None:
    """Install a synthetic path-free executable into the fully bound fixture."""

    reference = bundle.reference_generator
    relative = reference["executable"]["path"]
    path = bundle.fixture_root / relative
    path.write_bytes(script)
    path.chmod(0o700)
    binding = {
        "path": relative,
        "sha256": hashlib.sha256(script).hexdigest(),
        "size_bytes": len(script),
    }
    reference["executable"] = binding
    receipt_artifact = next(
        artifact
        for artifact in bundle.fixture_artifacts
        if artifact["artifact_id"] == "expected-receipt"
    )
    receipt_path = bundle.fixture_root / receipt_artifact["path"]
    receipt = json.loads(receipt_path.read_text())
    receipt["generator"]["executable"] = {
        "sha256": binding["sha256"],
        "size_bytes": binding["size_bytes"],
    }
    receipt["receipt_sha256"] = receipts.receipt_sha256(receipt)
    receipt_bytes = common.canonical_bytes(receipt)
    receipt_path.write_bytes(receipt_bytes)
    receipt_artifact["sha256"] = hashlib.sha256(receipt_bytes).hexdigest()
    receipt_artifact["size_bytes"] = len(receipt_bytes)
    bundle.fixture_binding = _write(
        bundle.input_root,
        "contracts/fixtures-v2.json",
        common.canonical_bytes(bundle.fixture_manifest),
    )
    bundle.descriptor["fixtures"]["manifest"] = bundle.fixture_binding
    bundle.descriptor["fixtures"]["artifact_root_sha256"] = fixtures.artifact_root_sha256(
        bundle.fixture_manifest
    )
    independent = bundle.descriptor["execution_options"]["case_invocations"][0][
        "independent_decode"
    ]
    independent["executable"] = binding
    candidate = bundle.descriptor["candidate"]
    independent["structural_independence_sha256"] = common.canonical_digest(
        runs.INDEPENDENCE_CONTRACT,
        runs._structural_independence_payload(
            candidate_identity=candidate,
            runtime_sha256=bundle.build_manifest["runtime_sha256"],
            generator=reference,
        ),
    )
    bundle.descriptor["execution_options_sha256"] = common.canonical_digest(
        runs.OPTIONS_CONTRACT, bundle.descriptor["execution_options"]
    )
    bundle.descriptor_bytes = common.canonical_bytes(bundle.descriptor)
    bundle.descriptor_binding = _write(
        bundle.input_root, "run/run-descriptor.json", bundle.descriptor_bytes
    )


class AvifIndependentJoinV2Tests(unittest.TestCase):
    def test_launcher_chains_only_bound_candidate_and_independent_executables(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            # The synthetic candidate only echoes the bound fixture. The synthetic
            # independent executable computes the received-frame hash and emits a
            # canonical join output. This verifies the descriptor/FD/sandbox
            # wiring, not native libgav1 behavior.
            _replace_bound_runner(bundle, b"#!/bin/sh\nexec /bin/cat\n")
            script = b'''#!/usr/bin/python3
import hashlib
import sys
candidate=sys.stdin.buffer.read()
rgba=bytes([7,9,11,0,20,30,40,64,80,90,100,128,200,210,220,255])
header=bytearray(384)
header[0:8]=b"BGDLGJ01"; header[8:10]=(1).to_bytes(2,"big")
header[12:16]=(2).to_bytes(4,"big"); header[16:20]=(2).to_bytes(4,"big"); header[20:24]=(100).to_bytes(4,"big",signed=True)
header[24:32]=len(rgba).to_bytes(8,"big")
header[32:64]=hashlib.sha256(candidate).digest()
for index, offset in enumerate(range(64,352,32)):
    header[offset:offset+32]=hashlib.sha256(bytes([index])).digest()
header[160:192]=hashlib.sha256(rgba).digest()
header[192:224]=hashlib.sha256(bytes([0,64,128,255])).digest()
for offset in (352,356,360,364): header[offset:offset+4]=(64).to_bytes(4,"big")
sys.stdout.buffer.write(header); sys.stdout.buffer.write(rgba)
'''
            _replace_bound_independent_decoder(bundle, script)

            output = io.BytesIO()
            join.run_join(
                descriptor=bundle.input_root / "run/run-descriptor.json",
                input_root=bundle.input_root,
                case_id="accepted-encode",
                output=output,
            )

            result = output.getvalue()
            self.assertEqual(result[:8], b"BGDLGJ01")
            self.assertEqual(len(result), 384 + len(bundle.source_rgba))
            self.assertEqual(result[384:], bundle.source_rgba)

    def test_launcher_rejects_nonaccepted_case_before_candidate_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            with self.assertRaisesRegex(common.CodecV2Error, "accepted AVIF encode"):
                join.run_join(
                    descriptor=bundle.input_root / "run/run-descriptor.json",
                    input_root=bundle.input_root,
                    case_id="rejected-quality",
                    output=io.BytesIO(),
                )


if __name__ == "__main__":
    unittest.main()
