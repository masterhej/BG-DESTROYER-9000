#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-946684800}"
export TZ=UTC
export LANG=C.UTF-8
export LC_ALL=C.UTF-8

target_a="${BG_DESTROYER_REPRO_TARGET_A:-/tmp/bg-destroyer-repro-a}"
target_b="${BG_DESTROYER_REPRO_TARGET_B:-/tmp/bg-destroyer-repro-b}"

echo "Building unsigned release binary twice with SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}"
CARGO_TARGET_DIR="$target_a" cargo build --release -p bg-destroyer-desktop --locked -q
CARGO_TARGET_DIR="$target_b" cargo build --release -p bg-destroyer-desktop --locked -q

binary_a="$target_a/release/bg-destroyer-desktop"
binary_b="$target_b/release/bg-destroyer-desktop"
hash_a="$(shasum -a 256 "$binary_a" | awk '{print $1}')"
hash_b="$(shasum -a 256 "$binary_b" | awk '{print $1}')"

report="$repo_root/dist/reproducible-build/macos-unsigned-binary.json"
mkdir -p "$(dirname "$report")"
cat >"$report" <<EOF
{
  "schemaVersion": 1,
  "target": "$(uname -m)-apple-darwin",
  "artifact": "bg-destroyer-desktop release executable",
  "sourceDateEpoch": ${SOURCE_DATE_EPOCH},
  "buildA": {
    "cargoTargetDir": "${target_a}",
    "sha256": "${hash_a}"
  },
  "buildB": {
    "cargoTargetDir": "${target_b}",
    "sha256": "${hash_b}"
  },
  "byteIdentical": $([ "$hash_a" = "$hash_b" ] && echo true || echo false)
}
EOF

if [ "$hash_a" != "$hash_b" ]; then
  echo "unsigned release binaries differ:"
  echo "  A $hash_a"
  echo "  B $hash_b"
  exit 1
fi

echo "unsigned release binaries are byte-identical: $hash_a"
echo "wrote $report"
