#!/usr/bin/env python3
"""Sign an update manifest for the BG Destroyer 9000 opt-in update channel.

The manifest JSON is signed over the canonical unsigned payload (all fields except
`signature`). Release signing keys must live only in protected environments.

Usage:
  UPDATE_SIGNING_PRIVATE_KEY_HEX=<64-hex-bytes> \\
    python3 scripts/sign-update-manifest.py releases/update-manifest.json

For local development only, RFC 8032 test vector 1 may be used:
  export UPDATE_SIGNING_PRIVATE_KEY_HEX=9d61b19defd5a60ba844af492ec2cc44844992f0d88e3ead2aee05458d352215
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2

    private_key_hex = os.environ.get("UPDATE_SIGNING_PRIVATE_KEY_HEX", "").strip()
    if not private_key_hex:
        print(
            "UPDATE_SIGNING_PRIVATE_KEY_HEX is required",
            file=sys.stderr,
        )
        return 2

    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        print(
            "Install cryptography to sign update manifests: pip install cryptography",
            file=sys.stderr,
        )
        return 2

    manifest_path = Path(sys.argv[1])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("signature"):
        print("Refusing to re-sign a manifest that already has a signature", file=sys.stderr)
        return 2

    unsigned = {
        "schemaVersion": manifest["schemaVersion"],
        "channel": manifest["channel"],
        "version": manifest["version"],
        "publishedAt": manifest["publishedAt"],
        "releaseNotes": manifest["releaseNotes"],
        "rollbackGuidance": manifest["rollbackGuidance"],
        "artifacts": manifest["artifacts"],
    }
    payload = json.dumps(unsigned, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    private_key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key_hex))
    signature = private_key.sign(payload)
    manifest["signature"] = signature.hex()
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Signed {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
