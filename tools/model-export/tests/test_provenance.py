import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from export_tools.provenance import ProvenanceError, load_source_manifest, verify_source_dir


REVISION = "1" * 40


def make_manifest(filename: str, payload: bytes) -> dict:
    return {
        "schema_version": 1,
        "model": {"id": "fixture", "revision": REVISION},
        "files": [
            {
                "filename": filename,
                "url": "https://example.invalid/fixture",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
                "role": "test-fixture",
            }
        ],
    }


class ProvenanceTests(unittest.TestCase):
    def test_verifies_exact_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = b"immutable fixture"
            (root / "fixture.bin").write_bytes(payload)
            manifest_path = root / "sources.json"
            manifest_path.write_text(
                json.dumps(make_manifest("fixture.bin", payload)), encoding="utf-8"
            )
            verified = verify_source_dir(manifest_path, root)
            self.assertEqual(verified[0].size_bytes, len(payload))

    def test_rejects_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = b"expected"
            (root / "fixture.bin").write_bytes(b"tampered")
            manifest_path = root / "sources.json"
            manifest_path.write_text(
                json.dumps(make_manifest("fixture.bin", expected)), encoding="utf-8"
            )
            with self.assertRaisesRegex(ProvenanceError, "SHA-256 mismatch"):
                verify_source_dir(manifest_path, root)

    def test_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = root / "sources.json"
            manifest_path.write_text(
                json.dumps(make_manifest("../escape", b"x")), encoding="utf-8"
            )
            with self.assertRaisesRegex(ProvenanceError, "unsafe source filename"):
                load_source_manifest(manifest_path)

    def test_rejects_mutable_revision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = make_manifest("fixture.bin", b"x")
            manifest["model"]["revision"] = "main"
            manifest_path = root / "sources.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ProvenanceError, "full 40-character Git commit"):
                load_source_manifest(manifest_path)


if __name__ == "__main__":
    unittest.main()
