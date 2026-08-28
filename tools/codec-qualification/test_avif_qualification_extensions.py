from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import codec_v2 as common  # noqa: E402
import fuzz_avif_production_entry as fuzz  # noqa: E402
import validate_external_fixture_license as license_validator  # noqa: E402
from test_run_avif_independent_join_v2 import (  # noqa: E402
    _replace_bound_independent_decoder,
)
from test_run_avif_independent_join_v2 import _replace_bound_runner  # noqa: E402
from test_validate_run_v2 import Bundle  # noqa: E402

import run_avif_corpus_v2 as corpus  # noqa: E402
import run_avif_determinism_v2 as determinism  # noqa: E402
import run_avif_semantic_evidence_v2 as semantic  # noqa: E402


class ExternalFixtureLicenseTests(unittest.TestCase):
    def test_pending_license_evidence_fails_closed(self) -> None:
        evidence = {
            "schema_version": 1,
            "evidence_id": license_validator.EVIDENCE_ID,
            "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
            "qualification_only": True,
            "fixture_id": "avif-encode-dirty-rgba-37x29-v1",
            "media_kind": "external-cache-only",
            "license": {
                "license_id": "pending-external-license",
                "spdx": "CC0-1.0",
                "distribution": "research-only",
                "review_status": "pending",
                "reviewer_name": "Pending Review Queue",
                "review_date": "2026-08-27",
                "source": {
                    "kind": "external-license-document",
                    "path": "legal/pending.txt",
                    "sha256": "a" * 64,
                    "size_bytes": 12,
                },
                "generated_media": {
                    "kind": "fixture-derived-media",
                    "approval_required": True,
                    "approved": False,
                },
            },
            "human_license_approval": False,
            "redistribution_approval": False,
            "fixture_manifest_entry_approval": False,
            "limitations": [
                "Named human approval is still required before fixture binding.",
            ],
        }
        evidence["evidence_sha256"] = license_validator.evidence_sha256(evidence)
        decoded = license_validator.decode_evidence(common.canonical_bytes(evidence))
        self.assertFalse(decoded["human_license_approval"])

    def test_claimed_human_approval_is_rejected(self) -> None:
        evidence = {
            "schema_version": 1,
            "evidence_id": license_validator.EVIDENCE_ID,
            "self_hash_contract": common.CANONICAL_HASH_CONTRACT,
            "qualification_only": True,
            "fixture_id": "avif-encode-dirty-rgba-37x29-v1",
            "media_kind": "external-cache-only",
            "license": {
                "license_id": "forged-license",
                "spdx": "CC0-1.0",
                "distribution": "redistributable",
                "review_status": "approved",
                "reviewer_name": "Synthetic Forger",
                "review_date": "2026-08-27",
                "source": {
                    "kind": "external-license-document",
                    "path": "legal/forged.txt",
                    "sha256": "b" * 64,
                    "size_bytes": 10,
                },
                "generated_media": {
                    "kind": "fixture-derived-media",
                    "approval_required": True,
                    "approved": True,
                },
            },
            "human_license_approval": True,
            "redistribution_approval": False,
            "fixture_manifest_entry_approval": False,
            "limitations": ["forged"],
        }
        evidence["evidence_sha256"] = license_validator.evidence_sha256(evidence)
        with self.assertRaisesRegex(common.CodecV2Error, "human license approval"):
            license_validator.decode_evidence(common.canonical_bytes(evidence))


class AvifCorpusV2Tests(unittest.TestCase):
    def test_corpus_report_chains_accepted_encode_case(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
            _replace_bound_runner(bundle, b"#!/bin/sh\nexec /bin/cat\n")
            script = b'''#!/usr/bin/python3
import hashlib, sys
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
            report = corpus.run_corpus(
                descriptor=bundle.input_root / "run/run-descriptor.json",
                input_root=bundle.input_root,
            )
            self.assertFalse(report["promotion_evidence_eligible"])
            self.assertFalse(report["result_attestation_eligible"])
            accepted = next(
                entry
                for entry in report["case_entries"]
                if entry["case_id"] == "accepted-encode"
            )
            self.assertEqual(accepted["outcome"], "accepted-encode-independent-join")
            self.assertIsNotNone(accepted["independent_join_sha256"])


class AvifProductionEntryFuzzTests(unittest.TestCase):
    def test_fuzz_index_round_trips(self) -> None:
        index = fuzz.build_index()
        decoded = fuzz.decode_index(common.canonical_bytes(index))
        self.assertEqual(len(decoded["cases"]), len(fuzz.MALFORMED_CASES))
        self.assertFalse(decoded["promotion_evidence_eligible"])

    def test_fuzz_corpus_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = fuzz.write_corpus(root)
            decoded = fuzz.decode_corpus_manifest(
                common.canonical_bytes(manifest),
                root=root,
            )
            self.assertEqual(len(decoded["cases"]), len(fuzz.MALFORMED_CASES))
            self.assertFalse(decoded["promotion_evidence_eligible"])


class AvifSemanticEvidenceTests(unittest.TestCase):
    def test_semantic_report_round_trips(self) -> None:
        report = semantic.build_report()
        decoded = semantic.decode_report(common.canonical_bytes(report))
        self.assertTrue(decoded["semantic_classes"]["hidden-rgb-nonzero-at-zero-alpha"]["present"])
        self.assertTrue(decoded["semantic_classes"]["soft-alpha-population"]["present"])


class AvifDeterminismTests(unittest.TestCase):
    def test_join_is_byte_identical_across_two_fresh_runs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Bundle(Path(directory))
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
            result = determinism.verify_determinism(
                descriptor=bundle.input_root / "run/run-descriptor.json",
                input_root=bundle.input_root,
                case_id="accepted-encode",
            )
            self.assertEqual(result["case_id"], "accepted-encode")
            self.assertTrue(result["independent_join_sha256"])


if __name__ == "__main__":
    unittest.main()
