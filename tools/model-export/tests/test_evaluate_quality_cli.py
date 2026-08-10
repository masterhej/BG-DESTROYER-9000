from __future__ import annotations

import contextlib
import io
import unittest
from unittest.mock import patch

import evaluate_quality


class EvaluateQualityCliTests(unittest.TestCase):
    @staticmethod
    def _arguments(*extra: str) -> list[str]:
        return [
            "--manifest",
            "manifest.json",
            "--corpus-cache",
            "corpus-cache",
            "--baseline-index",
            "baseline.json",
            "--candidate-index",
            "candidate.json",
            *extra,
            "--report",
            "quality.json",
        ]

    @patch("evaluate_quality.write_json_atomic")
    @patch("evaluate_quality.evaluate_quality_paths")
    def test_numeric_pass_without_human_review_returns_nonzero(
        self, evaluate_paths: unittest.mock.Mock, write_report: unittest.mock.Mock
    ) -> None:
        evaluate_paths.return_value = {
            "numeric_status": "passed",
            "promotion_eligibility": {"status": "incomplete", "eligible": False},
        }
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = evaluate_quality.main(self._arguments())

        self.assertEqual(exit_code, 1)
        self.assertIn("quality numeric passed; promotion incomplete", output.getvalue())
        self.assertEqual(evaluate_paths.call_args.args[4], [])
        write_report.assert_called_once()

    @patch("evaluate_quality.write_json_atomic")
    @patch("evaluate_quality.evaluate_quality_paths")
    def test_bound_review_is_forwarded_and_only_promotion_pass_returns_zero(
        self, evaluate_paths: unittest.mock.Mock, write_report: unittest.mock.Mock
    ) -> None:
        evaluate_paths.return_value = {
            "numeric_status": "passed",
            "promotion_eligibility": {"status": "passed", "eligible": True},
        }
        exit_code = evaluate_quality.main(
            self._arguments("--human-review", "review.json")
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            [path.as_posix() for path in evaluate_paths.call_args.args[4]],
            ["review.json"],
        )
        write_report.assert_called_once()


if __name__ == "__main__":
    unittest.main()
