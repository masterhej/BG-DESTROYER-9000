#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 EMPTY_BUILD_DIRECTORY" >&2
  exit 2
fi

readonly build_root="$1"
readonly source_dir="$build_root/onnxruntime"
readonly ort_commit="da9b5e364c465de65c49d91e696cd6485270757f"

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "x86_64" ]]; then
  echo "this script must run on an Intel Mac" >&2
  exit 1
fi
if [[ -e "$source_dir" ]]; then
  echo "refusing to reuse existing source directory: $source_dir" >&2
  exit 1
fi

mkdir -p "$build_root"
git clone --filter=blob:none --no-checkout https://github.com/microsoft/onnxruntime.git "$source_dir"
git -C "$source_dir" checkout --detach "$ort_commit"
"$source_dir/build.sh" \
  --config Release \
  --parallel \
  --skip_tests \
  --compile_no_warning_as_error \
  --use_xcode

echo "ORT_LIB_LOCATION=$source_dir/build/MacOS/Release"
echo "ORT_LIB_PROFILE=Release"
