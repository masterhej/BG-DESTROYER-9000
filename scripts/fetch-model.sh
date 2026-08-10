#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 OUTPUT_FILE" >&2
  exit 2
fi

readonly output_file="$1"
readonly model_url="https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"
readonly expected_sha="309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"

mkdir -p "$(dirname "$output_file")"
curl --fail --location --retry 3 --output "$output_file.part" "$model_url"
actual_sha="$(shasum -a 256 "$output_file.part" | awk '{print $1}')"
if [[ "$actual_sha" != "$expected_sha" ]]; then
  echo "model checksum mismatch: expected $expected_sha, got $actual_sha" >&2
  exit 1
fi
mv "$output_file.part" "$output_file"

