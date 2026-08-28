#!/usr/bin/env python3
"""Verify fresh-process determinism for descriptor-bound AVIF independent joins.

This qualification-only harness runs the accepted encode/join chain twice through
separate temporary outputs and requires byte-identical independent join frames. It
does not claim installed-package isolation or promotion evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
from pathlib import Path
from typing import Sequence

import codec_v2 as common
import run_avif_independent_join_v2 as join


EXIT_FAILURE = 70


def _digest_join(
    *, descriptor: Path, input_root: Path, case_id: str
) -> tuple[bytes, str]:
    with tempfile.TemporaryFile() as output:
        join.run_join(
            descriptor=descriptor,
            input_root=input_root,
            case_id=case_id,
            output=output,
        )
        output.seek(0)
        payload = output.read()
    return payload, hashlib.sha256(payload).hexdigest()


def verify_determinism(*, descriptor: Path, input_root: Path, case_id: str) -> dict[str, str]:
    first_payload, first_sha256 = _digest_join(
        descriptor=descriptor, input_root=input_root, case_id=case_id
    )
    second_payload, second_sha256 = _digest_join(
        descriptor=descriptor, input_root=input_root, case_id=case_id
    )
    if first_payload != second_payload or first_sha256 != second_sha256:
        raise common.CodecV2Error(
            "independent join is not byte-identical across two fresh-process runs"
        )
    return {
        "case_id": case_id,
        "independent_join_sha256": first_sha256,
        "byte_length": str(len(first_payload)),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor", required=True, type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    parser.add_argument("--case-id", required=True)
    arguments = parser.parse_args(argv)
    try:
        result = verify_determinism(
            descriptor=arguments.descriptor,
            input_root=arguments.input_root,
            case_id=arguments.case_id,
        )
    except (common.CodecV2Error, OSError, ValueError) as error:
        print(f"AVIF determinism v2 check failed: {error}", file=sys.stderr)
        return EXIT_FAILURE
    print(
        "deterministic "
        f"case={result['case_id']} "
        f"bytes={result['byte_length']} "
        f"sha256={result['independent_join_sha256']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
