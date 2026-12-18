#!/usr/bin/env bash
# Qualification-only adapter compatible with run_avif_production_entry_fuzz_v1.py --execute.
# Requires BG_DESTROYER_AVIF_CASE_WORKER_BIN to point at a built bg-avif-case-worker.
set -euo pipefail
worker="${BG_DESTROYER_AVIF_CASE_WORKER_BIN:?set BG_DESTROYER_AVIF_CASE_WORKER_BIN to the native worker binary}"
payload="${1:?payload path required}"
exec python3 "$(dirname "$(readlink -f "$0")")/run_avif_case_worker_fuzz_executor.py" \
  --worker "$worker" "$payload"
