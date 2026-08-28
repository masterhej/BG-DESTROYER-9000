#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

if ! git diff --quiet || ! git diff --cached --quiet || [ -n "$(git ls-files --others --exclude-standard)" ]; then
  echo "working tree is not clean; commit and push before dispatching hosted CI" >&2
  exit 1
fi

branch="$(git rev-parse --abbrev-ref HEAD)"
if ! git rev-parse "@{u}" >/dev/null 2>&1; then
  echo "no upstream branch configured; push with -u origin HEAD first" >&2
  exit 1
fi

local_sha="$(git rev-parse HEAD)"
remote_sha="$(git rev-parse "@{u}")"
if [ "$local_sha" != "$remote_sha" ]; then
  echo "local HEAD ($local_sha) differs from upstream ($remote_sha); push first" >&2
  exit 1
fi

echo "Dispatching CI workflow on $branch ($local_sha)"
gh workflow run ci.yml --ref "$branch"
run_id="$(gh run list --workflow=ci.yml --branch="$branch" --limit 1 --json databaseId --jq '.[0].databaseId')"
echo "Watching run $run_id"
gh run watch "$run_id"
