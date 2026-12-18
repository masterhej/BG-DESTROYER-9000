# Hosted CI blocker (2026-08-28)

## Symptom

GitHub Actions runs complete in ~2 seconds with **every job failing** and **zero
steps executed**. Job records show empty `runner_name` and `runner_id: 0`.

## Observed runs

| Run ID | Trigger | SHA | URL |
| --- | --- | --- | --- |
| 33151264489 | push to `main` | `13f9caf` | https://github.com/masterhej/BG-DESTROYER-9000/actions/runs/33151264489 |
| 33151378317 | `workflow_dispatch` | `13f9caf` | https://github.com/masterhej/BG-DESTROYER-9000/actions/runs/33151378317 |

Repository Actions permissions API reports `enabled: true` and
`allowed_actions: all`.

## Likely causes

1. **Private repository minute quota exhausted** on the account plan.
2. **Spending limit** reached for Actions minutes.
3. **Organization policy** blocking hosted runners for private repos.

This pattern is **not** a workflow YAML defect: local `pnpm test`, Clippy, and
`pnpm release:smoke:linux` all pass.

## Resolution checklist

1. GitHub → Settings → Billing & plans → confirm Actions minutes remaining.
2. GitHub → repository Settings → Actions → General → verify workflows allowed.
3. If under an org, confirm org Actions policy permits hosted runners.
4. Re-run after quota/policy fix:

```bash
gh workflow run ci.yml --ref main
gh run watch "$(gh run list --workflow=ci.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
```

5. Record green `native-shell` and `reproducible-*` job URLs in `plan.md` lines
306, 309, and 311.

## Local substitutes until hosted CI works

```bash
pnpm test
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
pnpm release:smoke:linux
pnpm release:repro:linux
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/codec-qualification -p 'test_*.py'
```
