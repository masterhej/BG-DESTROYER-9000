import json
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VALIDATOR = REPO_ROOT / "scripts" / "packaged-smoke" / "validate-report.py"


def run_validator(report: dict) -> subprocess.CompletedProcess[str]:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json") as handle:
        json.dump(report, handle)
        handle.flush()
        return subprocess.run(
            ["python3", str(VALIDATOR), handle.name],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )


class ValidateReportTests(unittest.TestCase):
    def test_accepts_valid_report(self) -> None:
        result = run_validator(
            {
                "schemaVersion": 1,
                "portraitOutput": "portrait.png",
                "landscapeOutput": "landscape.png",
                "portraitFixtureId": "orientation-2",
                "landscapeFixtureId": "orientation-3",
                "modelVerified": True,
                "cancellationConfirmed": True,
            }
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("packaged smoke report accepted", result.stdout)

    def test_rejects_missing_fields(self) -> None:
        result = run_validator({"schemaVersion": 1, "modelVerified": True})
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing report fields", result.stderr)

    def test_rejects_unverified_model(self) -> None:
        result = run_validator(
            {
                "schemaVersion": 1,
                "portraitOutput": "portrait.png",
                "landscapeOutput": "landscape.png",
                "modelVerified": False,
                "cancellationConfirmed": True,
            }
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("model was not verified", result.stderr)

    def test_require_golden_rejects_missing_fixture_ids(self) -> None:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json") as handle:
            json.dump(
                {
                    "schemaVersion": 1,
                    "portraitOutput": "portrait.png",
                    "landscapeOutput": "landscape.png",
                    "modelVerified": True,
                    "cancellationConfirmed": True,
                },
                handle,
            )
            handle.flush()
            result = subprocess.run(
                ["python3", str(VALIDATOR), handle.name, "--require-golden"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("portraitFixtureId", result.stderr)


if __name__ == "__main__":
    unittest.main()
