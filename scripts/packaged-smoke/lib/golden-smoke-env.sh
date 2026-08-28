#!/usr/bin/env bash

golden_smoke_prepare() {
  local script_dir repo_root cache_root materializer paths runner
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  repo_root="$(cd "$script_dir/../../.." && pwd)"
  materializer="$repo_root/scripts/packaged-smoke/materialize-golden-fixtures.py"
  cache_root="$(mktemp -d)"
  export BG_DESTROYER_GOLDEN_SMOKE_CACHE="$cache_root"

  if [[ -x "$repo_root/tools/model-export/.venv/bin/python" ]]; then
    runner=("$repo_root/tools/model-export/.venv/bin/python" "$materializer")
  elif command -v uv >/dev/null 2>&1 && [[ -f "$repo_root/tools/model-export/uv.lock" ]]; then
    runner=(uv run --directory "$repo_root/tools/model-export" --frozen python "$materializer")
  else
    runner=(python3 "$materializer")
  fi

  if ! paths="$("${runner[@]}" --cache-root "$cache_root" --json)"; then
    echo "golden smoke fixture materialization failed" >&2
    return 1
  fi

  export BG_DESTROYER_SMOKE_PORTRAIT_INPUT="$(
    python3 -c 'import json,sys; print(json.load(sys.stdin)["portrait"])' <<<"$paths"
  )"
  export BG_DESTROYER_SMOKE_LANDSCAPE_INPUT="$(
    python3 -c 'import json,sys; print(json.load(sys.stdin)["landscape"])' <<<"$paths"
  )"
}
