#!/usr/bin/env python3
"""Minimal client for the AVIF case-worker qualification protocol."""

from __future__ import annotations

import struct
from typing import Final

REQUEST_MAGIC: Final[bytes] = b"BGDCWREQ"
RESPONSE_MAGIC: Final[bytes] = b"BGDCWRES"
PROTOCOL_VERSION: Final[int] = 1
REQUEST_HEADER_BYTES: Final[int] = 24
RESPONSE_HEADER_BYTES: Final[int] = 80

OPERATION_DECODE: Final[int] = 1
STATUS_DECODED: Final[int] = 1
STATUS_REJECTED: Final[int] = 3
STATUS_WORKER_ERROR: Final[int] = 4


class CaseWorkerProtocolError(ValueError):
    """Raised when a worker frame is malformed."""


def build_decode_request(payload: bytes) -> bytes:
    if len(payload) == 0:
        raise CaseWorkerProtocolError("decode payload must be nonempty for the worker protocol")
    if len(payload) > 64 * 1024 * 1024:
        raise CaseWorkerProtocolError("decode payload exceeds the worker 64 MiB bound")
    header = bytearray(REQUEST_HEADER_BYTES)
    header[0:8] = REQUEST_MAGIC
    header[8:10] = struct.pack(">H", PROTOCOL_VERSION)
    header[10] = OPERATION_DECODE
    header[12:14] = struct.pack(">H", 0)
    header[16:24] = struct.pack(">Q", len(payload))
    return bytes(header) + payload


def response_status(response: bytes) -> int:
    if len(response) < RESPONSE_HEADER_BYTES:
        raise CaseWorkerProtocolError("worker response is shorter than the 80-byte header")
    if response[0:8] != RESPONSE_MAGIC:
        raise CaseWorkerProtocolError("worker response magic is unsupported")
    version = struct.unpack(">H", response[8:10])[0]
    if version != PROTOCOL_VERSION:
        raise CaseWorkerProtocolError("worker response protocol version is unsupported")
    return response[10]
