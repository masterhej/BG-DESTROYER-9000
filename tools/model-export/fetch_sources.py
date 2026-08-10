#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from export_tools.provenance import ProvenanceError, fetch_sources


SCRIPT_DIR = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch and verify the exact BiRefNet export sources."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=SCRIPT_DIR / "sources.json",
        help="immutable source manifest (default: tools/model-export/sources.json)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="directory that will receive the verified source files",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        verified = fetch_sources(args.manifest.resolve(), args.output_dir.resolve())
    except ProvenanceError as error:
        raise SystemExit(f"source verification failed: {error}") from error
    print(
        json.dumps(
            {"status": "verified", "files": [item.as_dict() for item in verified]},
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
