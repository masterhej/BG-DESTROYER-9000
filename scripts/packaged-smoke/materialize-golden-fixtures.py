#!/usr/bin/env python3
"""Materialize hash-pinned golden-corpus procedural inputs for packaged smoke.

Generates only the portrait and landscape orientation fixtures from
`quality/golden/v1/manifest.json` without downloading Commons media.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "model-export"))

from export_tools.generator import generate_pair  # noqa: E402

SMOKE_CASES: tuple[dict[str, object], ...] = (
    {
        "fixture_id": "orientation-2",
        "role": "portrait",
        "cache_path": "generated/inputs/orientation-2.tiff",
        "expected_sha256": "0f7420d1c904a981904280b5d76518e7f739de1e6a18c74424854c1df30406e7",
        "parameters": {
            "recipe": "orientation-asymmetric",
            "width": 320,
            "height": 480,
            "seed": 102,
            "orientation": 2,
            "input_mode": "RGBA",
        },
    },
    {
        "fixture_id": "orientation-3",
        "role": "landscape",
        "cache_path": "generated/inputs/orientation-3.tiff",
        "expected_sha256": "5a1d9f406a1951b8fea6189e7104bb81148ed3d1fef632fc532c4f8429e593c5",
        "parameters": {
            "recipe": "orientation-asymmetric",
            "width": 480,
            "height": 320,
            "seed": 103,
            "orientation": 3,
            "input_mode": "RGBA",
        },
    },
)


def materialize(cache_root: Path) -> dict[str, str]:
    paths: dict[str, str] = {}
    for case in SMOKE_CASES:
        pair = generate_pair(case["parameters"])  # type: ignore[arg-type]
        destination = cache_root / str(case["cache_path"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(pair.input.data)
        digest = hashlib.sha256(pair.input.data).hexdigest()
        expected = str(case["expected_sha256"])
        if digest != expected:
            raise ValueError(
                f"{case['fixture_id']} sha256 mismatch: expected {expected}, got {digest}"
            )
        paths[str(case["role"])] = str(destination.resolve())
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache-root",
        type=Path,
        required=True,
        help="directory that receives generated/inputs/* fixtures",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print portrait and landscape absolute paths as JSON on stdout",
    )
    arguments = parser.parse_args()
    try:
        paths = materialize(arguments.cache_root.resolve())
    except (OSError, ValueError) as error:
        print(f"golden smoke fixture materialization failed: {error}", file=sys.stderr)
        return 1
    if arguments.json:
        print(json.dumps(paths, sort_keys=True))
    else:
        print(f"portrait={paths['portrait']}")
        print(f"landscape={paths['landscape']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
