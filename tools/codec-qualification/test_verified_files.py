from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import verified_files


class VerifiedFileTests(unittest.TestCase):
    def test_exact_regular_file_uses_one_verified_handle(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            data = b"content-addressed evidence\n"
            path.write_bytes(data)
            observed = verified_files.read_verified_bytes(
                path,
                "evidence",
                maximum=1024,
                minimum=1,
                expected_size=len(data),
                expected_sha256=hashlib.sha256(data).hexdigest(),
            )
            self.assertEqual(observed, data)

    def test_symlink_and_path_replacement_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "evidence.bin"
            path.write_bytes(b"original")
            link = root / "evidence-link.bin"
            link.symlink_to(path)
            with self.assertRaisesRegex(
                verified_files.VerifiedFileError, "regular file, not a symlink"
            ):
                verified_files.read_verified_bytes(link, "evidence", maximum=1024)

            replacement = root / "replacement.bin"
            replacement.write_bytes(b"original")
            displaced = root / "displaced.bin"
            real_open = verified_files.os.open

            def replace_then_open(open_path: Path, flags: int) -> int:
                path.replace(displaced)
                replacement.replace(path)
                return real_open(open_path, flags)

            with mock.patch.object(
                verified_files.os, "open", side_effect=replace_then_open
            ), self.assertRaisesRegex(
                verified_files.VerifiedFileError,
                "changed between path validation and open",
            ):
                verified_files.read_verified_bytes(path, "evidence", maximum=1024)

    def test_in_place_mutation_while_consuming_verified_handle_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(b"original")
            with self.assertRaisesRegex(
                verified_files.VerifiedFileError,
                "changed while its verified handle was consumed",
            ):
                with verified_files.open_verified_reader(
                    path,
                    "evidence",
                    maximum=1024,
                    expected_size=8,
                    expected_sha256=hashlib.sha256(b"original").hexdigest(),
                ) as handle:
                    path.write_bytes(b"mutated!")
                    handle.read()


if __name__ == "__main__":
    unittest.main()
