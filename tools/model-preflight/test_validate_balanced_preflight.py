from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import validate_balanced_preflight as preflight  # noqa: E402


POLICY = ROOT / "models/preflight/balanced-v1/policy.json"
RECORD = ROOT / "models/preflight/balanced-v1/ben2-base.json"
CATALOG = ROOT / "models/candidates.json"


class BalancedPreflightTests(unittest.TestCase):
    def test_ben2_record_is_valid_but_blocked_before_export(self) -> None:
        summary = preflight.validate_record(RECORD, POLICY, CATALOG)
        self.assertEqual(summary["candidate_id"], "ben2-base")
        self.assertEqual(summary["decision"], "blocked-before-export")
        self.assertEqual(summary["blocked_gate"], "checkpoint-redistribution-rights")
        with self.assertRaisesRegex(preflight.PreflightBlocked, "not eligible for export"):
            preflight.require_export_eligible(summary)

    def test_policy_hash_tampering_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = root / "policy.json"
            record_path = root / "record.json"
            catalog_path = root / "candidates.json"
            policy_path.write_bytes(POLICY.read_bytes() + b"\n")
            record = json.loads(RECORD.read_text(encoding="utf-8"))
            record["policy"]["path"] = str(policy_path)
            record_path.write_text(json.dumps(record), encoding="utf-8")
            catalog_path.write_bytes(CATALOG.read_bytes())
            with self.assertRaisesRegex(preflight.PreflightError, "policy SHA-256"):
                preflight.validate_record(record_path, policy_path, catalog_path)

    def test_catalog_checkpoint_tampering_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = root / "policy.json"
            record_path = root / "record.json"
            catalog_path = root / "candidates.json"
            policy_path.write_bytes(POLICY.read_bytes())
            record = json.loads(RECORD.read_text(encoding="utf-8"))
            record["policy"]["path"] = str(policy_path)
            record["policy"]["sha256"] = hashlib.sha256(policy_path.read_bytes()).hexdigest()
            record_path.write_text(json.dumps(record), encoding="utf-8")
            catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
            for candidate in catalog["candidates"]:
                if candidate.get("id") == "ben2-base":
                    candidate["source_checkpoint"]["sha256"] = "0" * 64
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            with self.assertRaisesRegex(preflight.PreflightError, "immutable catalog facts"):
                preflight.validate_record(record_path, policy_path, catalog_path)

    def test_later_gate_cannot_pass_after_a_legal_block(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = root / "policy.json"
            record_path = root / "record.json"
            catalog_path = root / "candidates.json"
            policy_path.write_bytes(POLICY.read_bytes())
            catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
            record = copy.deepcopy(json.loads(RECORD.read_text(encoding="utf-8")))
            record["policy"]["path"] = str(policy_path)
            record["policy"]["sha256"] = hashlib.sha256(policy_path.read_bytes()).hexdigest()
            record["gates"]["immutable-weight-identity"]["evidence"][
                "candidates_catalog"
            ] = str(catalog_path)
            record["gates"]["training-data-provenance"] = {
                "status": "passed",
                "evidence": {"report": {"path": "evidence.json", "sha256": "1" * 64, "size_bytes": 1}},
                "notes": "An illegal attempt to skip the prior legal gate.",
            }
            record_path.write_text(json.dumps(record), encoding="utf-8")
            for candidate in catalog["candidates"]:
                if candidate.get("id") == "ben2-base":
                    candidate["preflight"]["policy"] = str(policy_path)
                    candidate["preflight"]["record"] = str(record_path)
                    candidate["preflight"]["record_sha256"] = hashlib.sha256(
                        record_path.read_bytes()
                    ).hexdigest()
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            with self.assertRaisesRegex(preflight.PreflightError, "cannot pass after a blocked gate"):
                preflight.validate_record(record_path, policy_path, catalog_path)

    def test_cli_returns_nonzero_for_expected_export_rejection(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(HERE / "validate_balanced_preflight.py"),
                str(RECORD),
                "--policy",
                str(POLICY),
                "--catalog",
                str(CATALOG),
                "--require-export-eligible",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 3)
        self.assertIn("checkpoint-redistribution-rights", result.stderr)


if __name__ == "__main__":
    unittest.main()
