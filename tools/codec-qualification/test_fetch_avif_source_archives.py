#!/usr/bin/env python3
"""Tests for fetch_avif_source_archives.sh."""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent / "fetch_avif_source_archives.sh"
REPO_ROOT = Path(__file__).resolve().parents[2]


class FetchAvifSourceArchivesTests(unittest.TestCase):
    def test_rejects_relative_destination(self) -> None:
        completed = subprocess.run(
            [str(SCRIPT), "relative-cache"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("absolute path", completed.stderr)

    def test_rejects_repository_destination(self) -> None:
        completed = subprocess.run(
            [str(SCRIPT), str(REPO_ROOT / "codec-archives")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("outside the repository", completed.stderr)

    def test_rejects_stale_archive_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory)
            stale = dest / "libavif-1.4.2.tar.gz"
            stale.write_bytes(b"stale")
            completed = subprocess.run(
                [str(SCRIPT), str(dest)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("refusing stale", completed.stderr)


if __name__ == "__main__":
    unittest.main()
