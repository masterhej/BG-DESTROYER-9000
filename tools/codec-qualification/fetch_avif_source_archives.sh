#!/usr/bin/env bash
# Fetch and hash-verify the three pinned AVIF candidate source archives.
# Qualification-only: writes outside the repository; libgav1 remains a separate
# sealed archive with its own contract in docs/codec-qualification/.
set -euo pipefail

dest="${1:-}"
if [[ -z "${dest}" ]]; then
  echo "usage: $0 /absolute/output-directory" >&2
  exit 2
fi
if [[ "${dest}" != /* ]]; then
  echo "destination must be an absolute path outside the repository" >&2
  exit 2
fi
case "${dest}" in
  *BG-DESTROYER-9000*) echo "destination must remain outside the repository" >&2; exit 2 ;;
esac

mkdir -p "${dest}"

fetch() {
  local name="$1" url="$2" expected_sha="$3" expected_size="$4"
  local path="${dest}/${name}"
  if [[ -f "${path}" ]]; then
    local observed_sha observed_size
    observed_sha="$(sha256sum "${path}" | awk '{print $1}')"
    observed_size="$(wc -c < "${path}")"
    if [[ "${observed_sha}" == "${expected_sha}" && "${observed_size}" -eq "${expected_size}" ]]; then
      echo "ok ${name}: reused ${path}"
      return 0
    fi
    echo "refusing stale ${path}; remove it or choose a fresh directory" >&2
    exit 1
  fi
  curl -fsSL -o "${path}.partial" "${url}"
  local observed_sha observed_size
  observed_sha="$(sha256sum "${path}.partial" | awk '{print $1}')"
  observed_size="$(wc -c < "${path}.partial")"
  if [[ "${observed_sha}" != "${expected_sha}" || "${observed_size}" -ne "${expected_size}" ]]; then
    echo "archive mismatch for ${name}: sha=${observed_sha} size=${observed_size}" >&2
    rm -f "${path}.partial"
    exit 1
  fi
  mv "${path}.partial" "${path}"
  echo "ok ${name}: ${path}"
}

fetch libavif-1.4.2.tar.gz \
  'https://github.com/AOMediaCodec/libavif/archive/c5240fc79fe5c2407e10afd35f5505ef6333ea49.tar.gz' \
  '5e9aa73e43af8021a57d744712ee0bc145267863afb7c9b118723a15dbd4cfbf' \
  14677263

fetch dav1d-1.5.3.tar.xz \
  'https://downloads.videolan.org/pub/videolan/dav1d/1.5.3/dav1d-1.5.3.tar.xz' \
  '732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011' \
  1022836

fetch libaom-3.14.1.tar.gz \
  'https://storage.googleapis.com/aom-releases/libaom-3.14.1.tar.gz' \
  '44bf90dbd23e734d50e70a8c41c285193922938bd0d3bc2ee56764d181d55ef5' \
  6368868

echo "verified AVIF source archives in ${dest}"
