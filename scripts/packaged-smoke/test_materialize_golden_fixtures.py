import json
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "packaged-smoke" / "materialize-golden-fixtures.py"


class MaterializeGoldenFixturesTests(unittest.TestCase):
    def test_materializes_hash_pinned_portrait_and_landscape_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [
                    "python3",
                    str(SCRIPT),
                    "--cache-root",
                    directory,
                    "--json",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            paths = json.loads(result.stdout)
            self.assertTrue(Path(paths["portrait"]).is_file())
            self.assertTrue(Path(paths["landscape"]).is_file())
            self.assertTrue(paths["portrait"].endswith("orientation-2.tiff"))
            self.assertTrue(paths["landscape"].endswith("orientation-3.tiff"))


if __name__ == "__main__":
    unittest.main()
