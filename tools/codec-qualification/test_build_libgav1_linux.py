from __future__ import annotations

import hashlib
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_libgav1_linux as builder


class Libgav1SourceBuildTests(unittest.TestCase):
    def test_arguments_require_explicit_archive_and_output(self) -> None:
        with self.assertRaises(SystemExit):
            builder.parse_arguments([])

    def test_contract_identity_is_explicit_and_diagnostic_only(self) -> None:
        self.assertEqual(builder.REPORT_ID, "bgd-libgav1-source-build-linux-x64-v1")
        self.assertEqual(builder.REPORT_SCHEMA_VERSION, 1)
        self.assertEqual(builder.ARCHIVE_MEMBER_COUNT, 408)
        self.assertEqual(builder.ARCHIVE_REGULAR_BYTES, 7_383_465)
        self.assertEqual(builder.EXPECTED_STATIC_SIZE_BYTES, 2_501_492)
        self.assertEqual(builder.VIRTUAL_BUILD_ROOT, Path("/tmp/bg-avif-libgav1-source"))
        self.assertEqual(
            set(builder.REQUIRED_ENVIRONMENT),
            {"HOME", "LANG", "LC_ALL", "PATH", "SOURCE_DATE_EPOCH", "TZ"},
        )

    def test_compile_contract_requires_exact_count_and_all_four_definitions(self) -> None:
        line = "/usr/bin/c++ -DLIBGAV1_MAX_THREADS=1 -DLIBGAV1_ENABLE_LOGGING=0 -DLIBGAV1_MAX_BITDEPTH=8 -DLIBGAV1_THREADPOOL_USE_STD_MUTEX=1 -c source.cc"
        result = builder.validate_compile_commands("\n".join([line] * 117))
        self.assertEqual(result["cxx_command_count"], 117)
        with self.assertRaisesRegex(builder.BuildError, "expected 117"):
            builder.validate_compile_commands("\n".join([line] * 116))
        with self.assertRaisesRegex(builder.BuildError, "ENABLE_LOGGING"):
            builder.validate_compile_commands("\n".join([line.replace("-DLIBGAV1_ENABLE_LOGGING=0 ", "")] * 117))

    def test_archive_topology_rejects_duplicate_link_and_drift(self) -> None:
        members = []
        for index in range(builder.ARCHIVE_REGULAR_FILE_COUNT):
            entry = tarfile.TarInfo(f"src/{index}.cc")
            entry.size = 0
            members.append(entry)
        for index in range(builder.ARCHIVE_DIRECTORY_COUNT):
            entry = tarfile.TarInfo(f"directory-{index}")
            entry.type = tarfile.DIRTYPE
            members.append(entry)
        with self.assertRaisesRegex(builder.BuildError, "topology mismatch"):
            builder.validate_archive_members(members)
        duplicate = tarfile.TarInfo("src/0.cc")
        duplicate.size = 0
        with self.assertRaisesRegex(builder.BuildError, "duplicate"):
            builder.validate_archive_members([duplicate, duplicate])
        nested = []
        for index in range(builder.ARCHIVE_REGULAR_FILE_COUNT):
            entry = tarfile.TarInfo(f"enclosing/src/{index}.cc")
            entry.size = builder.ARCHIVE_REGULAR_BYTES if index == 0 else 0
            nested.append(entry)
        for index in range(builder.ARCHIVE_DIRECTORY_COUNT):
            entry = tarfile.TarInfo(f"enclosing/directory-{index}")
            entry.type = tarfile.DIRTYPE
            nested.append(entry)
        with self.assertRaisesRegex(builder.BuildError, "enclosing root"):
            builder.validate_archive_members(nested)
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        with self.assertRaisesRegex(builder.BuildError, "unsupported member type"):
            builder.validate_archive_members([link])

    def test_content_addressed_writer_is_canonical_and_durable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = builder.write_content_addressed(root / "evidence", "report", {"b": 2, "a": 1}, relative_to=root)
            expected = b'{"a":1,"b":2}\n'
            self.assertEqual(identity["sha256"], hashlib.sha256(expected).hexdigest())
            self.assertEqual((root / identity["path"]).read_bytes(), expected)

    def test_snapshot_rejects_wrong_archive_identity_before_opening_tar(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "not-libgav1.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                info = tarfile.TarInfo("file")
                info.size = 1
                bundle.addfile(info, io.BytesIO(b"x"))
            with self.assertRaisesRegex(builder.BuildError, "size mismatch"):
                builder.validate_archive_path(str(archive))

    def test_cross_run_identity_rejects_archive_or_header_mismatch(self) -> None:
        run = {
            "static_archive": {"sha256": "a", "size_bytes": 1},
            "public_headers": [{"source_relative_path": "src/gav1/decoder.h", "sha256": "b", "size_bytes": 2}],
        }
        observed = builder._cross_run_identity([run, run])
        self.assertTrue(observed["static_archive_byte_identical"])
        changed = {**run, "static_archive": {"sha256": "c", "size_bytes": 1}}
        with self.assertRaisesRegex(builder.BuildError, "static archives"):
            builder._cross_run_identity([run, changed])


if __name__ == "__main__":
    unittest.main()
