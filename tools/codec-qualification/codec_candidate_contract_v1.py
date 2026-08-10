#!/usr/bin/env python3
"""Shared canonical identity for codec candidate execution contracts.

This module contains the one v1 candidate-contract projection consumed by both
qualification run revisions.  Keeping it separate prevents the v2 validator from
silently depending on the entire v1 run validator and its unrelated path reader.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


CANDIDATE_CONTRACT_ID = "bgd-codec-candidate-execution-contract-v1"
CANDIDATE_CONTRACT_FIELDS = (
    "schema_version",
    "candidate_id",
    "format_family",
    "capabilities",
    "source_components",
    "decode_contract",
    "encode_contract",
    "security_contract",
)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def candidate_contract_sha256(candidate: dict[str, Any]) -> str:
    """Hash only the frozen candidate fields that define runtime behavior."""

    value = {key: candidate[key] for key in CANDIDATE_CONTRACT_FIELDS}
    envelope = {"contract": CANDIDATE_CONTRACT_ID, "value": value}
    return hashlib.sha256(_canonical_bytes(envelope)).hexdigest()
