from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import golden_corpus


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = REPOSITORY_ROOT / "quality" / "golden" / "v1" / "manifest.json"


class GoldenCorpusCliTests(unittest.TestCase):
    def test_checked_in_development_manifest_passes_but_release_stays_blocked(self) -> None:
        common = [
            "--repository-root",
            str(REPOSITORY_ROOT),
            "validate",
            "--manifest",
            str(MANIFEST_PATH),
        ]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(golden_corpus.main([*common, "--mode", "development"]), 0)
            self.assertEqual(golden_corpus.main([*common, "--mode", "release"]), 1)

    def test_development_validate_and_verify_fail_when_coverage_fails(self) -> None:
        failed_summary = {
            "coverage": {"passed": False},
            "licenses": {"passed": True},
            "quality_evidence": {"passed": False},
            "passed": False,
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repository"
            cache = root / "cache"
            repository.mkdir()
            cache.mkdir()
            common = ["--repository-root", str(repository)]
            with (
                patch.object(golden_corpus, "load_manifest", return_value={}),
                patch.object(
                    golden_corpus,
                    "manifest_summary",
                    return_value=failed_summary,
                ),
                patch.object(golden_corpus, "verify_materialized", return_value=1),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    golden_corpus.main(
                        [*common, "validate", "--manifest", "ignored.json"]
                    ),
                    1,
                )
                self.assertEqual(
                    golden_corpus.main(
                        [
                            *common,
                            "verify",
                            "--manifest",
                            "ignored.json",
                            "--cache-root",
                            str(cache),
                        ]
                    ),
                    1,
                )


if __name__ == "__main__":
    unittest.main()
