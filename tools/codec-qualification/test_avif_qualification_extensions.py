from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import codec_v2 as common  # noqa: E402
import avif_case_worker_client as worker_client  # noqa: E402
import fuzz_avif_production_entry as fuzz  # noqa: E402
import run_avif_case_worker_fuzz_executor as worker_fuzz_executor  # noqa: E402
import run_avif_production_entry_fuzz_v1 as production_fuzz  # noqa: E402
import validate_avif_cve_review_v1 as cve_review  # noqa: E402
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


class AvifProductionEntrySecurityReportTests(unittest.TestCase):
    def test_dry_run_report_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fuzz.write_corpus(root)
            report = production_fuzz.build_dry_run_report(root)
            decoded = production_fuzz.decode_report(common.canonical_bytes(report), corpus_root=root)
            self.assertEqual(decoded["execution_mode"], "dry-run")
            self.assertFalse(decoded["promotion_evidence_eligible"])
            self.assertTrue(all(case["outcome"] == "not-executed" for case in decoded["case_results"]))

    def test_mock_executor_records_handled_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fuzz.write_corpus(root)
            executor = root / "mock-executor.sh"
            executor.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            executor.chmod(0o755)
            report = production_fuzz.execute_corpus(
                root,
                executor,
                timeout_ms=production_fuzz.DEFAULT_TIMEOUT_MS,
                require_sanitizers=False,
            )
            decoded = production_fuzz.decode_report(common.canonical_bytes(report), corpus_root=root)
            self.assertEqual(decoded["execution_mode"], "native-executor")
            self.assertTrue(
                all(case["outcome"] == "handled-rejection" for case in decoded["case_results"])
            )
            self.assertEqual(decoded["retained_regressions"], [])


class AvifCveReviewEvidenceTests(unittest.TestCase):
    def test_pending_cve_review_round_trips(self) -> None:
        evidence = cve_review.build_evidence()
        decoded = cve_review.decode_evidence(common.canonical_bytes(evidence))
        self.assertFalse(decoded["human_cve_review_approval"])
        self.assertFalse(decoded["promotion_evidence_eligible"])
        self.assertEqual(decoded["review_status"], "pending")

    def test_claimed_human_cve_approval_is_rejected(self) -> None:
        evidence = cve_review.build_evidence()
        evidence["human_cve_review_approval"] = True
        evidence["evidence_sha256"] = cve_review.evidence_sha256(evidence)
        with self.assertRaisesRegex(common.CodecV2Error, "human approval"):
            cve_review.decode_evidence(common.canonical_bytes(evidence))


class AvifCaseWorkerClientTests(unittest.TestCase):
    def test_decode_request_frame_matches_protocol(self) -> None:
        payload = b"\x00\x00\x00\x08ftyp"
        frame = worker_client.build_decode_request(payload)
        self.assertTrue(frame.startswith(worker_client.REQUEST_MAGIC))
        self.assertEqual(frame[10], worker_client.OPERATION_DECODE)
        self.assertEqual(frame[24:], payload)

    def test_response_status_parses_rejected(self) -> None:
        header = bytearray(worker_client.RESPONSE_HEADER_BYTES)
        header[0:8] = worker_client.RESPONSE_MAGIC
        header[8:10] = (1).to_bytes(2, "big")
        header[10] = worker_client.STATUS_REJECTED
        self.assertEqual(worker_client.response_status(bytes(header)), worker_client.STATUS_REJECTED)


class AvifCaseWorkerFuzzExecutorTests(unittest.TestCase):
    def test_empty_payload_is_treated_as_pre_worker_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            payload = Path(directory) / "empty.bin"
            payload.write_bytes(b"")
            exit_code, message = worker_fuzz_executor.run_case(
                Path("/nonexistent/worker"),
                payload,
                timeout_seconds=worker_fuzz_executor.DEFAULT_TIMEOUT_SECONDS,
            )
            self.assertEqual(exit_code, 0)
            self.assertIn("empty-input-skipped", message)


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
