# BG Destroyer 9000 handoff

Read `AGENTS.md`, `plan.md`, and `docs/research.md` completely before changing
code. The earliest unblocked implementation work is confirming hosted CI evidence
for `native-shell` (AppImage/.deb/.rpm/Windows/macOS packaged smokes) and the
`reproducible-{linux,macos,windows}` jobs, or continuing AVIF qualification
scaffolding locally. External blockers remain sealed AVIF archives, model
promotion, HEIC legal clearance, and release signing credentials.

## 2026-08-28 — AVIF v4 toolchain blocker doc + fuzz executor wrapper

- Outcome: `docs/codec-qualification/avif-v4-linux-toolchain-blocker.md` consolidates
  reproducible host/archive blockers; shell wrapper aligns case-worker fuzz executor
  with production fuzz `--execute`; fetch-script guard tests added.
- Files: `docs/codec-qualification/avif-v4-linux-toolchain-blocker.md`,
  `run_avif_case_worker_fuzz_executor.sh`, `test_fetch_avif_source_archives.py`,
  `README.md`, `plan.md`.
- Verification: 231 codec qualification tests pass; `pnpm test` pass.
- Next task: matching-toolchain v4 rebuild per blocker doc, then native worker + fuzz.

## 2026-08-28 — AVIF case-worker fuzz executor scaffold

- Outcome: qualification-only worker protocol client and fuzz executor adapt malformed
  corpus payloads to the gated `bg-avif-case-worker` once a native binary exists;
  empty inputs skip pre-protocol as expected production pre-decode rejection.
- Files: `avif_case_worker_client.py`, `run_avif_case_worker_fuzz_executor.py`,
  `test_avif_qualification_extensions.py`, `README.md`, `plan.md`.
- Verification: 228 codec qualification tests pass.
- Decisions: worker adapter is not the production entry point; native worker build
  still requires v4 static archives and all qualification opt-in sentinels.
- Next task: matching-toolchain v4 rebuild, then
  `run_avif_production_entry_fuzz_v1.py --execute run_avif_case_worker_fuzz_executor.py`.

## 2026-08-28 — AVIF archive fetch + toolchain blocker evidence

- Outcome: `fetch_avif_source_archives.sh` verifies and caches the three pinned
  libavif/dav1d/libaom archives; reproducible v4 rebuild blocked by host toolchain
  drift (bubblewrap/meson/GCC/Python) and libgav1 archive size drift; local Linux
  packaged smoke still passes.
- Files: `tools/codec-qualification/fetch_avif_source_archives.sh`,
  `tools/codec-qualification/README.md`, `plan.md`.
- Verification: fetch script verified archives at `/tmp/bgd-avif-archives-verify`;
  `build_avif_linux.py` rejection captured exact observed vs pinned tool versions;
  `BG_DESTROYER_TEST_MODEL=/tmp/bg-destroyer-u2netp.onnx pnpm release:smoke:linux` passed.
- Decisions: archive fetch is qualification-only and external-cache; changing pinned
  tool identities requires a new source-build report, not silent host acceptance.
- Risks/blockers: need an isolated host with pinned bubblewrap 0.11.2, meson 1.11.2,
  GCC 16.1.1, Python 3.14.6, and the sealed libgav1 archive bytes; hosted CI still
  instant-fail.
- Next task: run `build_avif_linux.py` on a matching toolchain host, then native
  probes; or resolve hosted CI quota.

## 2026-08-28 — AVIF malformed-input security evidence scaffolding

- Outcome: malformed-input corpus expanded to ten cases; CI now dry-runs security
  reports and materializes pending CVE review evidence; new
  `validate_avif_cve_review_v1.py` binds pinned component revisions with mandatory
  `human_cve_review_approval=false`.
- Files: `validate_avif_cve_review_v1.py`, `run_avif_production_entry_fuzz_v1.py`,
  `fuzz_avif_production_entry.py`, `test_avif_qualification_extensions.py`,
  `.github/workflows/ci.yml`, `tools/codec-qualification/README.md`, `plan.md`.
- Verification: 225 codec qualification tests pass.
- Decisions: CVE and security reports remain qualification-only; hosted CI step
  validates corpus, dry-run security report, and CVE evidence together when runners work.
- Risks/blockers: sealed v4/libgav1 archives absent; host meson is 1.12.0 while the
  pinned v4 build contract requires 1.11.2; hosted CI still instant-fail.
- Next task: supply pinned source archives and matching toolchain, build v4 bundle via
  `build_avif_linux.py`, then execute native probes; or resolve hosted CI quota first.

## 2026-08-28 — AVIF production-entry security-report scaffold

- Outcome: malformed-input corpus expanded to seven cases; new
  `run_avif_production_entry_fuzz_v1.py` emits dry-run or executor-backed security
  reports over the content-addressed corpus without claiming promotion evidence.
- Files: `tools/codec-qualification/run_avif_production_entry_fuzz_v1.py`,
  `tools/codec-qualification/fuzz_avif_production_entry.py`,
  `tools/codec-qualification/test_avif_qualification_extensions.py`,
  `tools/codec-qualification/README.md`, `plan.md`.
- Verification: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/codec-qualification -p 'test_*.py'` (223 OK); dry-run CLI smoke on `/tmp/bgd-avif-fuzz-corpus`.
- Decisions: security reports bind corpus/index hashes, record sanitizer observation,
  and retain regression input hashes only on unexpected executor outcomes; real
  `bg-pipeline-decode-before-allocation` sanitizer runs remain outstanding.
- Risks/blockers: sealed v4/libgav1 archives absent on host; hosted CI still instant-fail;
  registry security bridge unsatisfied.
- Next task: execute native `avif-independent-cross-binding` when sealed archives exist,
  then run sanitizer-backed fuzz against the production decode entry point.

## 2026-08-28 — Hosted CI infrastructure blocker

- Outcome: commit `13f9caf` pushed to `main`; hosted runs `33151264489` (push) and
  `33151378317` (workflow_dispatch) both failed in ~2s with zero steps and empty
  `runner_name` on all jobs. Actions permissions API reports enabled; likely
  private-repo minute/quota or org runner policy.
- Files: `plan.md` (blocker evidence on lines 306, 309, 311).
- Next task: resolve GitHub Actions billing/quota, re-run CI, then continue AVIF
  line 42 or section 4 signing when credentials exist.

## 2026-08-28 — Local CI preflight gates green

- Outcome: frontend check/build/test (88), workspace Clippy/tests, codec qualification
  (221), production-codec guard, license audit, format checks, and reproducible Linux
  probe all pass locally; TypeScript and formatting regressions from the release batch
  are fixed.
- Verification: `pnpm --dir apps/desktop check`, `test`, `build`, `format:check`;
  `cargo clippy --workspace --all-targets -- -D warnings`; `cargo test --workspace`;
  `node --test scripts/packaged-smoke/contract.test.mjs` (20).
- Risks/blockers: hosted `native-shell` and `reproducible-*` evidence still require
  commit, push, and `scripts/ci/dispatch-hosted-evidence.sh`.
- Next task: commit and push, then confirm hosted CI.

## 2026-08-28 — Golden fixtures wired through all packaged smokes

- Outcome: every Linux/Windows/macOS packaged-smoke harness now materializes
  hash-pinned golden-corpus `orientation-2`/`orientation-3` inputs through shared
  helpers; `validate-report.py --require-golden` enforces fixture IDs; CI
  `native-shell` syncs `tools/model-export` for materialization.
- Files: `scripts/packaged-smoke/lib/golden-smoke-env.sh`,
  `scripts/packaged-smoke/lib/GoldenSmokeEnv.ps1`, all platform harness scripts,
  `validate-report.py`, `.github/workflows/ci.yml`, `contract.test.mjs`, `plan.md`.
- Verification: contract tests (19 pass); validate/materialize Python tests pass;
  `golden_smoke_prepare` smoke on Linux x64; `pnpm release:smoke:linux` with golden
  fixtures passed (~93s, 2026-08-28).
- Next task: commit, push, then run `scripts/ci/dispatch-hosted-evidence.sh` to confirm
  hosted `native-shell` / `reproducible-*` CI evidence.

## 2026-08-28 — Golden-corpus procedural inputs in packaged smoke

- Outcome: packaged smoke now processes hash-pinned golden-corpus portrait/landscape
  procedural TIFF fixtures (`orientation-2`, `orientation-3`) when
  `BG_DESTROYER_SMOKE_PORTRAIT_INPUT`/`BG_DESTROYER_SMOKE_LANDSCAPE_INPUT` are set;
  `run-workspace-release-smoke.sh` materializes them automatically.
- Files: `scripts/packaged-smoke/materialize-golden-fixtures.py`,
  `scripts/packaged-smoke/run-workspace-release-smoke.sh`,
  `apps/desktop/src-tauri/src/packaged_smoke.rs`, `plan.md`.
- Verification: golden materialization test; `cargo test -p bg-destroyer-desktop packaged_smoke`;
  workspace-target `run-workspace-release-smoke.sh` with `BG_DESTROYER_TEST_MODEL` (~78s).
- Decisions: procedural CC0-generated corpus cases only; natural Commons media still blocked.
- Next task: push and confirm hosted `native-shell` / `reproducible-*` CI evidence.

## 2026-08-28 — Packaged smoke hang fixed and verified locally

- Outcome: `--packaged-smoke` now completes on a freshly built workspace-target
  release binary; cancellation fixture reduced to 96×64; ignored integration test
  added.
- Files: `apps/desktop/src-tauri/src/packaged_smoke.rs`, `plan.md`.
- Verification: workspace-target `target/release/bg-destroyer-desktop --packaged-smoke`
  with `BG_DESTROYER_TEST_MODEL` emitted valid JSON and passed
  `validate-report.py`; `cargo test -p bg-destroyer-desktop packaged_smoke` and
  ignored `full_packaged_smoke_with_verified_model`.
- Decisions: prior hangs were from running a stale pre-`--packaged-smoke` binary at
  `target/release/bg-destroyer-desktop` while sandbox builds wrote elsewhere.
- Next task: push and confirm hosted `native-shell` / `reproducible-*` CI evidence.

## 2026-08-27 — MSI/DMG install packaged smoke and CI dispatch

- Outcome: Windows MSI and macOS DMG install/uninstall smokes join the packaged
  harness set; CI `native-shell` runs them on Windows/macOS; `workflow_dispatch`
  enables manual CI runs; `scripts/packaged-smoke/contract.test.mjs` guards script
  and workflow wiring.
- Files: `scripts/packaged-smoke/windows-msi-install.ps1`,
  `scripts/packaged-smoke/macos-dmg-install.sh`,
  `scripts/packaged-smoke/lib/startup-network.ps1`,
  `scripts/packaged-smoke/contract.test.mjs`, `.github/workflows/ci.yml`,
  `package.json`, `plan.md`.
- Verification: `node --test scripts/packaged-smoke/contract.test.mjs` (14);
  combined policy/webview/contract suite (18 pass).
- Risks/blockers: hosted `native-shell` MSI/DMG phases and all reproducible CI jobs
  remain unproven until GitHub Actions executes on pushed commits.
- Next task: push and confirm hosted CI evidence for `native-shell` and
  `reproducible-{linux,macos,windows}`.

## 2026-08-27 — Cross-platform startup-network packaged smoke

- Outcome: Linux, Windows, and macOS packaged smokes now assert no startup network
  before `--packaged-smoke`. Windows adds silent NSIS install/uninstall coverage.
- Files: `scripts/packaged-smoke/lib/linux-startup-network.sh`,
  `scripts/packaged-smoke/lib/startup-network.ps1`,
  `scripts/packaged-smoke/windows-nsis-install.ps1`, Linux/Windows/macOS harness
  scripts, `.github/workflows/ci.yml`, `plan.md`.
- Verification: `python3 scripts/packaged-smoke/test_validate_report.py` (3);
  `cargo test -p bg-destroyer-desktop packaged_smoke` (1).
- Risks/blockers: hosted `native-shell` Windows NSIS phase and macOS startup launch
  remain unproven until CI executes.
- Next task: confirm hosted CI evidence for `native-shell` and
  `reproducible-{linux,macos,windows}`.

## 2026-08-27 — Linux RPM packaged smoke and shared report validation

- Outcome: Linux RPM install/remove smoke uses `rpm -ivh`/`rpm -e` instead of
  `apt-get`; AppImage, `.deb`, `.rpm`, and macOS smokes share
  `scripts/packaged-smoke/validate-report.py`.
- Files: `scripts/packaged-smoke/linux-rpm.sh`,
  `scripts/packaged-smoke/linux-appimage.sh`, `scripts/packaged-smoke/macos-dmg.sh`,
  `scripts/packaged-smoke/validate-report.py`, `plan.md`.
- Verification: `python3 scripts/packaged-smoke/validate-report.py` accepts a valid
  fixture report; `cargo test -p bg-destroyer-desktop packaged_smoke` (1);
  `node scripts/audit-release-licenses.mjs` (pass outside sandbox).
- Risks/blockers: first hosted `native-shell` RPM phase and all three reproducible
  CI jobs remain unproven until GitHub Actions runs them.
- Next task: confirm hosted CI evidence for `native-shell` and
  `reproducible-{linux,macos,windows}`, then continue section 4 signing/WebView2 VM
  evidence or AVIF qualification when sealed archives exist.


- Outcome: CI `model-smoke` now runs session-create, one-image inference, and
  active-run cancellation for the pinned U²-Net model on Linux x64, Windows x64,
  and macOS arm64.
- Files: `.github/workflows/ci.yml`, `plan.md`.
- Verification: local Linux `runtime_smoke` tests pass when
  `BG_DESTROYER_TEST_MODEL` is set; hosted matrix evidence is pending.
- Risks/blockers: Intel macOS x64 with source-built ORT still requires
  `macos-15-intel` or the self-hosted runner.

## 2026-08-27 — Cross-platform packaged smoke and reproducible CI

- Outcome: Windows and macOS `native-shell` CI can run `--packaged-smoke` on built
  release binaries; Linux unsigned reproducibility is enforced in a dedicated CI job.
- Files: `scripts/packaged-smoke/windows-installer.ps1`,
  `scripts/packaged-smoke/macos-dmg.sh`, `docs/release-signing.md`,
  `.github/workflows/ci.yml`, `plan.md`.
- Verification: `cargo test -p bg-destroyer-desktop packaged_smoke` (1); local Linux
  reproducible probe previously matched `a9aa57ef…ceab1`.
- Decisions: Windows/macOS smokes use the release binary directly; full
  install/uninstall and startup-network isolation remain Linux-only for now.
- Risks/blockers: first hosted `native-shell` Windows/macOS smoke runs and
  `reproducible-linux` job are unproven until CI executes.
- Next task: confirm hosted CI evidence, then AVIF qualification when sealed
  archives exist or release signing when credentials exist.

## 2026-08-27 — Windows WebView2 installer policy

- Outcome: default Windows NSIS/MSI builds use the online WebView2 bootstrapper;
  a separately labeled offline installer family embeds the full runtime for
  air-gapped installs.
- Files: `docs/webview2-policy.md`, `apps/desktop/src-tauri/tauri.windows.conf.json`,
  `apps/desktop/src-tauri/tauri.windows.offline.conf.json`,
  `scripts/build-windows-offline-installer.mjs`,
  `scripts/packaged-smoke/windows-webview2-policy.ps1`,
  `scripts/webview2-policy.test.mjs`, `.github/workflows/release.yml`, `plan.md`.
- Verification: `node --test scripts/webview2-policy.test.mjs` (2).
- Decisions: default artifact stays lean (`downloadBootstrapper`); offline build
  changes `productName` to `BG Destroyer 9000 (Offline WebView2)` and uses
  `offlineInstaller`; `skip` and silent default-to-offline remain rejected.
- Risks/blockers: clean Windows 10/11 VM install/launch/uninstall evidence for
  both installer families remains manual external QA.
- Next task: `plan.md` line 313 Intel Mac self-hosted runner, or line 308 signing
  when release credentials exist.

## 2026-08-27 — Release SBOM, notices, and license audit

- Outcome: release engineering can generate CycloneDX SBOMs for the shipping desktop crate
  and pnpm workspace, a complete generated license inventory, model provenance from
  `models/manifest.json`, optional package SHA-256 sums, and a content-addressed release
  manifest. CI and tag releases fail closed on forbidden, noncommercial, or unknown licenses.
- Files: `scripts/lib/license-policy.mjs`, `scripts/audit-release-licenses.mjs`,
  `scripts/generate-release-evidence.mjs`, `package.json`, `.github/workflows/ci.yml`,
  `.github/workflows/release.yml`, `plan.md`.
- Verification: `node --test scripts/lib/license-policy.test.mjs` (3), `node
  scripts/audit-release-licenses.mjs`, `node scripts/generate-release-evidence.mjs`
  producing `dist/release-evidence/{sbom-cargo.json,sbom-pnpm.json,license-notices.md,release-manifest.json}`.
- Decisions: pnpm SBOM is lockfile/license derived because `cyclonedx-npm` does not accept
  this pnpm workspace graph; Cargo SBOM is desktop-manifest scoped; `cargo-cyclonedx` 0.5.9
  installs into `.cache/release-tools` on first use.
- Risks/blockers: first hosted release upload of per-target evidence tarballs remains
  unproven; human legal review of model redistribution is still separate from dependency
  license scanning.
- Next task: `plan.md` line 311 unsigned reproducible artifact comparison, or line 42 AVIF
  qualification when sealed archives are available.

## 2026-08-27 — Linux packaged smoke harness

- Outcome: `--packaged-smoke` runs headless model verify/download, portrait/landscape
  pipeline processing, alpha decode checks, and active ONNX cancellation from the packaged
  binary. `scripts/packaged-smoke/linux-appimage.sh` adds Bubblewrap startup network
  isolation plus the smoke phase; CI Linux `native-shell` invokes it after fetching the
  pinned model.
- Files: `apps/desktop/src-tauri/src/packaged_smoke.rs`, `apps/desktop/src-tauri/src/main.rs`,
  `scripts/packaged-smoke/linux-appimage.sh`, `.github/workflows/ci.yml`, `plan.md`.
- Verification: `cargo test -p bg-destroyer-desktop packaged_smoke` (1), warning-free
  `cargo clippy -p bg-destroyer-desktop --all-targets -- -D warnings`,
  `BG_DESTROYER_TEST_MODEL=/tmp/bg-destroyer-u2netp.onnx cargo run -p bg-destroyer-desktop
  --release -- --packaged-smoke` on Linux x64.
- Decisions: smoke uses procedural portrait/landscape fixtures until the external golden
  corpus is legally cleared; Windows/macOS harnesses remain explicit stubs.
- Risks/blockers: full AppImage script requires rebuilding the package after code changes;
  install/uninstall automation for `.deb`/RPM/NSIS/DMG and Windows/macOS smokes remain open.
- Next task: `plan.md` line 42 AVIF qualification when sealed archives are available, or
  line 310 SBOM/notices generation.

## 2026-08-27 — Opt-in update channel and ORT thread benchmark

- Outcome: CHECK FOR UPDATES fetches a signed manifest only on user click, compares semver
  precedence, and shows release notes, rollback guidance, and an explicit open-download
  action. No background download or device fingerprinting. ORT intra-op thread counts 1/2/4/8
  are benchmarked into `models/benchmarks/ort-intra-threads-policy-v1.json` and loaded by
  `production_cpu_intra_threads` when the policy file is present.
- Files: `crates/bg-core/src/update_manifest.rs`, `apps/desktop/src-tauri/src/update.rs`,
  `apps/desktop/src/App.tsx`, `apps/desktop/src/types.ts`, `scripts/sign-update-manifest.py`,
  `releases/update-signing-public-key.hex`, `tools/engine-benchmark/src/main.rs`,
  `crates/bg-inference/src/lib.rs`, `models/benchmarks/ort-intra-threads-policy-v1.json`,
  `plan.md`.
- Verification: `cargo test -p bg-core -p bg-destroyer-desktop` (61), warning-free Clippy on
  changed crates, `pnpm --dir apps/desktop test` (88), `BG_DESTROYER_TEST_MODEL=/tmp/bg-destroyer-u2netp.onnx cargo run -p bg-engine-benchmark --release` on Linux x64.
- Decisions: Ed25519 signs canonical unsigned manifest JSON; production private keys stay in
  protected release environments; update download opens the signed artifact URL in the system
  browser rather than silent in-app fetch.
- Risks/blockers: the manifest URL is a placeholder until release hosting exists; packaged
  apps must ship or embed the ORT thread policy for production benefit outside the repo root.
- Next task: `plan.md` line 42 AVIF qualification when sealed archives are available, or line
  309 packaged smoke harness scaffolding.

## 2026-08-27 — Batch pause/resume scheduling

- Outcome: PAUSE BATCH stops scheduling after the current image without cancelling
  the remainder or implying ONNX is paused. RESUME BATCH continues queued work.
  STOP BATCH still cancels via the proven inference termination handle.
- Files: `apps/desktop/src/queueScheduler.ts`, `apps/desktop/src-tauri/src/lib.rs`,
  `apps/desktop/src-tauri/src/batch_executor.rs`, `apps/desktop/src/App.tsx`,
  `apps/desktop/src/types.ts`, `plan.md`, `docs/orenvo-benchmark.md`.
- Verification: `cargo test -p bg-destroyer-desktop` (31), `pnpm --dir apps/desktop
  test` (88), warning-free `cargo clippy -p bg-destroyer-desktop --all-targets --
  -D warnings` on Linux x64.
- Decisions: pause is a scheduling boundary only; `BatchSummary.paused` is set when
  remaining items stay queued; stop+cancelled finish returns to idle even if pause
  was requested.
- Risks/blockers: pause during Performance parallel batches drains in-flight workers
  but does not interrupt an active encode/decode on another slot until that item
  completes.
- Next task: `plan.md` line 57 signed opt-in update channel (manifest signing, UI,
  download flow) or line 42 AVIF when sealed archives are available.

## 2026-08-27 — Bounded parallelism and semver foundation

- Outcome: Standard/Performance batch throughput preference in the engine rail.
  Performance overlaps bounded decode/encode for conversion-only and Graphics &
  Text batches; AI removal stays sequential. Benchmark policy at
  `models/benchmarks/concurrency-policy-v1.json` recommends `ioConcurrency: 2`.
  Strict semver parse/compare added in `bg_core::semver` for the future update
  channel.
- Files: `apps/desktop/src-tauri/src/batch_executor.rs`,
  `apps/desktop/src-tauri/src/image_work.rs`, `crates/bg-core/src/batch.rs`,
  `crates/bg-core/src/semver.rs`, `tools/engine-benchmark/`,
  `models/benchmarks/concurrency-policy-v1.json`, `apps/desktop/src/App.tsx`,
  `apps/desktop/src/types.ts`, `plan.md`, `docs/orenvo-benchmark.md`.
- Verification: `cargo test -p bg-destroyer-desktop -p bg-core` (28 + 25),
  `cargo clippy -p bg-destroyer-desktop -p bg-core --all-targets -- -D warnings`,
  `pnpm --dir apps/desktop test` (81), `cargo run -p bg-engine-benchmark --release`
  on Linux x64.
- Decisions: preview work holds all IO slots exclusively; AI batches ignore
  `inferenceBoundParallelism` until monolithic pipeline stage gates exist.
- Risks/blockers: benchmark policy is host-measured; U²-Net scenario requires
  `BG_DESTROYER_TEST_MODEL`. AVIF qualification blockers unchanged.
- Next task: `plan.md` line 56 Pause/Resume queue state machine (or line 42 AVIF
  when sealed archives are available).

## Current truth

The source-build and static v2 contract work is complete at this checkpoint. The
real external Linux x64 v4 bundle passes the raw consumer and subordinate path-free
bridge. It is diagnostic evidence only: its registry gate effect is `none`, it
satisfies no registry payload bridge, and it proves neither independent decode
parity nor promotion.

The separate `libgav1` source-build producer is now implemented and has emitted
one external Linux x64 evidence bundle at
`/tmp/bg-avif-libgav1-source-build.qTmgLv`. Its content-addressed report is
`evidence/libgav1-source-build-report.992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12.json`.
It no-follow snapshots the pinned archive, validates its exact flat topology, makes
two fresh network-unshared builds at the fixed virtual path, rejects warnings and
unused CMake variables, checks 117 C++ commands/run for all four required defines,
and preserves seven public headers plus the static archive and symbol inventory.
Both runs reproduced `libgav1.a`
`4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b` / 2,501,492
bytes. This is same-host source-build evidence only; it does not bind or validate a
native wrapper, decode an AVIF, or affect production.

`tools/codec-probes/avif-libgav1` now also has a default-off Linux x64
`native-probe` feature. It binds that exact report, the report-root `clean-1`
archive/seven-header snapshot, and recorded GCC/ar/ranlib identities before
compiling its separate public-C-API C shim. The one-thread wrapper owns all
callback allocations, rejects sequence/depth/format/dimension/stride/resource
drift before allocation, lends raw planes only until explicit no-extra-frame/EOS
completion, and does not import candidate modules or codecs. Default extractor,
debug/release native callback/lifecycle, no-opt-in, and tampered-archive checks
have passed. The release test executable has no RPATH/RUNPATH or AVIF/libaom/
dav1d/libheif dynamic dependency. An ignored external smoke has decoded retained
quality-1/80/100 37×29 candidate containers through the extractor/wrapper join,
the fixed BT.601 converter, and raw container/sample/plane/RGBA hashing; all
observed alpha CICP 2/2/2, now frozen by the wrapper. This is not descriptor-bound
or candidate-colour parity evidence and changes no qualification/promotion claim.

`tools/codec-probes/avif-case-worker` is an isolated, qualification-only protocol
library with an explicitly gated Linux x64 native worker. It provides fixed
big-endian request/response frames, exact option decoding, bounded fallible payload
allocation, invalid-option streaming discard, single-frame EOF enforcement,
response payload SHA-256, response prevalidation before a large read, a path-free
runtime description operation, and shared streaming request writers. The streaming
writers require the source to end exactly at the declared bounded input length, so a
supervisor does not rebuild the protocol or allocate another full fixture copy.

The direct bounded decoder has `decode_with_phase` alongside its unchanged `decode`
API. It returns `BeforeFullDecode` through native parsing, flips to
`FullDecodeEntered` immediately before `avifDecoderNextImage`, and preserves that
fact for every later failure. Its exact combined-profile Linux test suite passes 47
tests, including both sides of the phase boundary.

The worker is **not a qualification runner**:

- it has a `native-worker` feature, `build.rs`, binary, direct decoder/encoder
  dependencies, exhaustive error mapping, and deterministic description response;
- the build fails unless all three opt-ins, Linux x64 host/target, and the exact
  combined profile are present; the direct dependencies share the same reviewed
  `BG_DESTROYER_AVIF_LIBAVIF_STATIC` input;
- normal description, success, and typed-rejection process paths emit one response
  and leave stderr empty; malformed frames become worker errors, not rejections;
- it does not enforce timeout, address-space, empty-environment, network isolation,
  or fresh-process policy itself;
- it does not bind a v2 execution request, run a corpus, write a result
  attestation, provide independent decoding, or produce promotion evidence.

`tools/codec-probes/avif-case-supervisor` is the separate feature-gated Linux x64
process boundary. Its fixed CLI accepts only canonical decode/encode terms and
stdin; it has no path, arbitrary executable, helper, environment, or working
directory option. It launches only `/proc/self/exe --worker`, writes the canonical
worker request, closes stdin, waits only to the descriptor-bound timeout, validates
the sole response, and forwards only that reserialized response. A child starts with
an empty environment and `/` working directory, then installs parent-death `SIGKILL`,
`RLIMIT_AS`, a private user/network namespace, explicit uid/gid maps, and
`no_new_privs` before codec work. Timeout, signal, malformed output, broken pipe,
or worker error is a supervisor failure—not a clean candidate rejection.

`tools/codec-qualification/run_avif_case_supervisor_v2.py` is the narrow anchored
adapter. It validates a v2 descriptor, selects exactly one bound case, opens the
bound supervisor binary and fixture from validated handles, invokes the supervisor
through the inherited `/proc/self/fd` descriptor with an empty environment, and
retains no artifact. It has no result root and cannot write or amend a v2
attestation. The checked fixture manifest remains empty, no v2 evidence document is
checked in, and the one codec candidate remains non-runnable.

## Protocol foundation status

The first independent audit findings are closed:

- `ValidatedEncodeRequest` and candidate-rejection facts are constructor-closed;
- rejection stage/progress pairs reject every ambiguous or impossible state;
- final/raw decode and encode dimensions are side- and pixel-bounded before a
  payload allocation, with final decode dimensions constrained to raw or swapped;
- invalid-option payloads are nonempty, capped, stream-consumed, and EOF-checked;
- the public streaming request APIs serialize valid or deliberately unsupported
  canonical options, so the supervisor does not duplicate the wire layout;
- the direct decoder's phase-bearing error wrapper makes `full_decode_started`
  truthful without changing the established `decode` API;
- clean-1 and clean-2 previously reproduced the same external worker release
  binary: 8,521,608 bytes, SHA-256
  `c8121cb374eb9266225a9830aebf1c1d3007db9c710de98da4eee00819000a8d`; no dynamic
  AVIF/AOM/dav1d dependency or RPATH/RUNPATH is present. Rebuild it because the
  shared protocol source changed.

## Latest handoff record — 2026-08-27 (Open with integration)

- Outcome: Explicit, reversible OS Open with / Process with integration with `--process-with` launch handling and engine-rail install/remove controls.
- Files: `apps/desktop/src-tauri/src/context_actions.rs`, `lib.rs`, `App.tsx`, `types.ts`, `styles.css`, `App.test.tsx`, `plan.md`
- Verification: `cargo clippy -p bg-destroyer-desktop --all-targets -- -D warnings`, `cargo test -p bg-destroyer-desktop`, `pnpm --dir apps/desktop check`, 81 frontend tests on Linux x64.
- Decisions: no associations at package install time; manifest tracks reversible platform hooks; macOS uses a helper script plus manual Finder Open With step.
- Risks/blockers: warm-launch file delivery to an already-running instance still needs a single-instance follow-up; Windows/macOS smokes remain for other runners.
- Next task: `plan.md` line 42 AVIF (external blockers) or line 55 bounded parallelism benchmarks.

## Exact next implementation order
  scaffolding, definition-input semantic evidence, fresh-process join determinism
  checks, hardened plane-identity validation, corpus/fuzz/license diagnostics, and
  updated `plan.md`/`HANDOFF.md` checkpoints. Production schema v2 remains frozen.
- Files:
  - `tools/codec-probes/avif-independent-cross-binding/`
  - `tools/codec-qualification/run_avif_corpus_v2.py`
  - `tools/codec-qualification/run_avif_semantic_evidence_v2.py`
  - `tools/codec-qualification/run_avif_determinism_v2.py`
  - `tools/codec-qualification/validate_external_fixture_license.py`
  - `tools/codec-qualification/fuzz_avif_production_entry.py`
  - `tools/codec-qualification/run_avif_independent_join_v2.py`
  - `tools/codec-qualification/test_avif_qualification_extensions.py`
  - `docs/codec-qualification/external-fixture-license-contract.md`
  - `plan.md`, `HANDOFF.md`
- Verification: 220 codec qualification tests pass; native independent-cross-binding
  not run (no sealed v4/libgav1 archives on host).
- Decisions: semantic and determinism reports are qualification-only and explicitly
  non-promotion; external fixture license remains `human_license_approval=false`.
- Risks/blockers: named-human fixture license, native archive execution, sanitizer
  fuzzing, legal/SBOM review, four-target installed-package smokes.
- Next task: execute native `avif-independent-cross-binding` on an isolated Linux x64
  host with sealed archives, then continue AVIF qualification per `plan.md` line 42.

## Exact next implementation order

1. Execute native `avif-independent-cross-binding` against sealed v4 and libgav1 archives on an isolated Linux x64 host, then bind the accepted encode→libgav1 decode receipts into a truthful v2 result attestation only after named-human-approved external fixture license evidence exists.
2. Complete transform/color/resource evidence and sanitizer-backed production-entry-point fuzzing with retained content-addressed regressions before changing any candidate gate.
3. Add a reviewed full corpus/result-attestation producer only after its complete fixture/output contract can remain truthful. It must atomically retain only bound external evidence, and the current empty fixture can never make its result promotion evidence.
4. Complete named legal review, notices/SBOM, and installed offline package smokes on Linux x64, Windows x64, macOS arm64, and macOS x64 before any schema-v3, picker, IPC, production dependency, or release-package AVIF support.

### Supervisor implementation constraints discovered at this checkpoint

Do not make the supervisor a second image implementation or a generic arbitrary
command launcher. `validate_run_v2.load_descriptor()` already returns a
`DescriptorContext` only after anchored validation of the registry, fixture manifest,
runner build, exact case request, and per-case bounded process options. The current
Python adapter consumes that context, selects one sorted case and matching
invocation, opens the named fixture and bound runner through its existing anchored
handles, and maps only typed options into the fixed supervisor CLI. The Rust
supervisor maps that CLI to the established worker frame and validates one
EOF-terminated response; neither reconstructs fixture or result semantics from ad
hoc CLI input.

The v2 process contract is fixed: `environment=[]`, `network_access=forbidden`,
`system_codec_access=forbidden`, `process_isolation=fresh-process`, one worker, a
descriptor-bound timeout, and a descriptor-bound address-space limit. Empty
environment, fresh worker, stdin closure, response framing, timeout, and process
failure classification are supervisor responsibilities. The current Rust boundary
implements a no-helper Linux namespace mechanism. It does not prove
installed-package isolation, four-target coverage, or independent decode; static
codec linkage alone is never such proof. No response, log, or raw plane emitted by
this supervisor may be called a v2 result attestation until the full
descriptor/corpus/output contract is implemented.

## External Linux v4 evidence

The canonical sealed bundle remains at:

```text
/tmp/bg-avif-offline-builder-v4-final2-bounded.TA3kUo
```

On 2026-08-28, `run_avif_linux_build_in_toolchain_container.sh` (Podman
`--privileged`, pinned Arch archive packages) reproduced two clean Linux x64
static stacks at `/tmp/bgd-avif-native-build` with report
`evidence/source-build-report.cc5a28e37879898631dc0caa576669c25754e1bdcccfed17973f804bc23c5524.json`
and inventory
`evidence/native-inventory.5c38fe33f6d10112dc67f3712a6c28376a92930acad4f3f0879625c893e1bec3.json`.
All four sealed static-library identities match; the combined runtime probe is
`60fcd8261e67e1880e9a88bebbc35821390d7b50614a1885efc933c80bfea89f` (not sealed
`c4cb26d2…`), so `validate_source_build.py` still fails on the exact
reproducibility contract until that mismatch is resolved.

The current external bundle is ephemeral `/tmp` evidence and must not be copied
into the repository:

```text
/tmp/bg-avif-offline-builder-v4-final2-bounded.TA3kUo
```

Important identities:

- report:
  `evidence/source-build-report.8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95.json`
  (15,940 bytes);
- inventory:
  `evidence/native-inventory.7904ea606890347de816625ec186a9d135bfe52486739d98792ec02e3f51253e.json`
  (58,183 bytes);
- combined libavif:
  `clean-1/artifacts/libavif-combined-candidate-stack/libavif.a`
  (`d5833a0d...` / 468,228 bytes);
- dav1d: `clean-1/artifacts/dav1d-static/libdav1d.a`
  (`8411d093...` / 2,036,884 bytes);
- libaom: `clean-1/artifacts/libaom-encode-static/libaom.a`
  (`9a1c2a1f...` / 7,372,012 bytes);
- combined libavif/dav1d headers: `clean-1/offline-stage/include`;
- libaom headers: `clean-1/stage-aom-8bit/include`.

Revalidate the exact raw evidence and bridge:

```bash
BGD_AVIF_V4_ROOT=/tmp/bg-avif-offline-builder-v4-final2-bounded.TA3kUo
BGD_AVIF_V4_REPORT="$BGD_AVIF_V4_ROOT/evidence/source-build-report.8a4b305f5b522a4df3346c984dd3012e20badeec5cf82030b00893228de81c95.json"

PYTHONDONTWRITEBYTECODE=1 python3 \
  tools/codec-qualification/validate_source_build.py \
  --bundle-root "$BGD_AVIF_V4_ROOT" \
  "$BGD_AVIF_V4_REPORT"

PYTHONDONTWRITEBYTECODE=1 python3 \
  tools/codec-qualification/validate_source_build_bridge.py \
  --bundle-root "$BGD_AVIF_V4_ROOT" \
  --descriptor /tmp/bgd-source-build-payload-descriptor-v1.json

BG_DESTROYER_SOURCE_BUILD_BUNDLE="$BGD_AVIF_V4_ROOT" \
BG_DESTROYER_SOURCE_BUILD_REPORT="$BGD_AVIF_V4_REPORT" \
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s tools/codec-qualification -p 'test_*.py' -v
```

Run the pure worker protocol checks with a repository-external target:

```bash
CARGO_TARGET_DIR=/tmp/bg-destroyer-avif-case-worker-target \
  cargo fmt \
  --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml -- --check

CARGO_TARGET_DIR=/tmp/bg-destroyer-avif-case-worker-target \
  cargo clippy \
  --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --offline --locked --all-targets -- -D warnings

CARGO_TARGET_DIR=/tmp/bg-destroyer-avif-case-worker-target \
  cargo test \
  --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --offline --locked
```

Use this exact native input mapping for the guarded worker. Keep the full
ambient-variable clearing list; add the worker sentinel shown below, and use a
fresh external target for every negative control:

```bash
BGD_AVIF_V4_ROOT=/tmp/bg-avif-offline-builder-v4-final2-bounded.TA3kUo
BGD_AVIF_WORKER_TARGET="$(mktemp -d /tmp/bg-avif-case-worker-native.XXXXXX)"

env -u PKG_CONFIG -u PKG_CONFIG_PATH -u PKG_CONFIG_LIBDIR \
    -u PKG_CONFIG_SYSROOT_DIR -u PKG_CONFIG_ALLOW_SYSTEM_CFLAGS \
    -u PKG_CONFIG_ALLOW_SYSTEM_LIBS -u PKG_CONFIG_ALL_STATIC \
    -u PKG_CONFIG_ALL_DYNAMIC -u HOST_PKG_CONFIG_PATH \
    -u HOST_PKG_CONFIG_LIBDIR -u HOST_PKG_CONFIG_SYSROOT_DIR \
    -u TARGET_PKG_CONFIG_PATH -u TARGET_PKG_CONFIG_LIBDIR \
    -u TARGET_PKG_CONFIG_SYSROOT_DIR -u AOM_NO_PKG_CONFIG \
    -u AOM_STATIC -u AOM_DYNAMIC -u CC -u CFLAGS -u AR -u ARFLAGS \
    -u RANLIB -u RANLIBFLAGS -u CPPFLAGS -u CPATH \
    -u C_INCLUDE_PATH -u CPLUS_INCLUDE_PATH -u OBJC_INCLUDE_PATH \
    -u COMPILER_PATH -u GCC_EXEC_PREFIX -u LD -u LDFLAGS \
    -u LIBRARY_PATH -u RUSTFLAGS -u CARGO_ENCODED_RUSTFLAGS \
    -u CARGO_BUILD_RUSTFLAGS -u RUSTC_WRAPPER \
    -u CRATE_CC_NO_DEFAULTS -u CC_ENABLE_DEBUG_OUTPUT \
    -u CC_SHELL_ESCAPED_FLAGS -u CC_FORCE_DISABLE \
BG_DESTROYER_AVIF_CASE_WORKER=qualification-only \
BG_DESTROYER_AVIF_NATIVE=qualification-only \
BG_DESTROYER_AVIF_AOM_NATIVE=qualification-only \
BG_DESTROYER_AVIF_DECODE_PROFILE=combined-candidate-v1 \
BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR="$BGD_AVIF_V4_ROOT/clean-1/offline-stage/include" \
BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR="$BGD_AVIF_V4_ROOT/clean-1/offline-stage/include" \
BG_DESTROYER_AVIF_AOM_INCLUDE_DIR="$BGD_AVIF_V4_ROOT/clean-1/stage-aom-8bit/include" \
BG_DESTROYER_AVIF_LIBAVIF_STATIC="$BGD_AVIF_V4_ROOT/clean-1/artifacts/libavif-combined-candidate-stack/libavif.a" \
BG_DESTROYER_AVIF_DAV1D_STATIC="$BGD_AVIF_V4_ROOT/clean-1/artifacts/dav1d-static/libdav1d.a" \
BG_DESTROYER_AVIF_AOM_STATIC="$BGD_AVIF_V4_ROOT/clean-1/artifacts/libaom-encode-static/libaom.a" \
BG_DESTROYER_AVIF_DECODE_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_DECODE_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_DECODE_RANLIB=/usr/bin/ranlib \
BG_DESTROYER_AVIF_AOM_CC=/usr/bin/gcc \
BG_DESTROYER_AVIF_AOM_AR=/usr/bin/ar \
BG_DESTROYER_AVIF_AOM_RANLIB=/usr/bin/ranlib \
CARGO_TARGET_DIR="$BGD_AVIF_WORKER_TARGET" \
  cargo test \
  --manifest-path tools/codec-probes/avif-case-worker/Cargo.toml \
  --features native-worker --offline --locked -- --nocapture
```

The current worker passes debug on clean-1 and release on clean-2. Their release
binaries are byte-identical at 8,521,608 bytes/SHA-256
`c8121cb374eb9266225a9830aebf1c1d3007db9c710de98da4eee00819000a8d`. The own-
opt-in omission and decoder-only archive controls fail closed; `ldd`/`readelf`/`nm`
show no dynamic AVIF/AOM/dav1d dependency or RPATH/RUNPATH and the expected static
symbols. Repeat this evidence only when the worker, probe, compiler, or native
inputs change. A successful Linux worker remains qualification evidence for that
host only; it does not cover Windows or either macOS target.

## Supervisor verification

Use the same full ambient-variable-clearing map and external combined-stack mapping
as the native worker, add
`BG_DESTROYER_AVIF_CASE_SUPERVISOR=qualification-only`, and use a fresh external
target directory. The native feature must be explicitly named:

```bash
CARGO_TARGET_DIR=/tmp/bg-avif-case-supervisor-native-target \
  cargo test \
  --manifest-path tools/codec-probes/avif-case-supervisor/Cargo.toml \
  --features native-supervisor --offline --locked -- --nocapture

CARGO_TARGET_DIR=/tmp/bg-avif-case-supervisor-native-target \
  cargo clippy \
  --manifest-path tools/codec-probes/avif-case-supervisor/Cargo.toml \
  --features native-supervisor --offline --locked --all-targets -- -D warnings
```

Build and inspect clean-1 debug and clean-2 release binaries. The no-supervisor-
sentinel and tampered-static-archive controls must fail closed. Confirm no dynamic
AVIF/AOM/dav1d dependency or `RPATH`/`RUNPATH`, then run
`tools/codec-qualification/test_run_avif_case_supervisor_v2.py` with
`BG_DESTROYER_AVIF_CASE_SUPERVISOR` set to the exact binary. This remains a
Linux-only diagnostic; do not treat the byte hash or one descriptor-bound rejection
as a promotion result.

## Required handoff record

- Outcome: One Linux x64 diagnostic AVIF case can now be invoked from a v2-bound
  fixture through a fresh sandboxed native worker. The desktop still does not accept
  or export AVIF, and no release AVIF support is available.
- Files: `tools/codec-probes/avif-case-supervisor/`,
  `tools/codec-probes/avif-case-worker/src/lib.rs`,
  `tools/codec-probes/avif-libgav1/`,
  `tools/codec-qualification/build_libgav1_linux.py`, and
  `tools/codec-qualification/test_build_libgav1_linux.py`,
  `tools/codec-probes/avif-libavif-aom/src/lib.rs`,
  `tools/codec-probes/avif-libavif-aom/Cargo.toml` and `Cargo.lock`,
  `tools/codec-qualification/run_avif_case_supervisor_v2.py`,
  `tools/codec-qualification/test_run_avif_case_supervisor_v2.py`,
  `tools/codec-qualification/validate_runner_build_manifest_v2.py`,
  `codecs/qualification/v2/runner-build-manifest.schema.json`, and the updated
  `AGENTS.md`, `plan.md`, `docs/research.md`,
  `docs/codec-qualification/independent-avif-decoder-research.md`, and
  `docs/codec-qualification/libgav1-source-build-contract.md`, and
  `docs/codec-qualification/independent-avif-probe-contract.md`, and
  qualification READMEs.
- Verification: Frozen pnpm install, frontend type-check/66 tests/build/format,
  workspace fmt/Clippy/86 Rust tests/desktop check, production-codec guard on all
  four target graphs, registry/fixture validators, ravif's 6 tests, and the real
  external 182-test codec suite passed. The direct combined decoder passed 47 tests
  in clean-1 debug and clean-2 release. The worker passed 13 pure tests and 19
  native-library plus 3 process tests in clean-1 debug/clean-2 release; both release
  binaries are 8,521,608 bytes/SHA-256
  `c8121cb374eb9266225a9830aebf1c1d3007db9c710de98da4eee00819000a8d`. The
  supervisor passed 2 pure, then 4 native-library plus 2 process tests in clean-1
  debug/clean-2 release; its two release binaries are 8,678,008 bytes/SHA-256
  `eb0ed8ad759464ddefb2adaa98e184c13fd3f126607fc0db25bc360a6b3731f0`, have no
  AVIF/AOM/dav1d dynamic dependency or RPATH/RUNPATH, and retain expected static
  symbols. Missing-supervisor-sentinel and decoder-only-archive controls failed
  closed. The launcher passed 3 fixture/binding tests plus the real descriptor-bound
  sandboxed rejection. Windows/macOS native and installed-package checks remain
  skipped because this is Linux-only diagnostic evidence. The direct encoder probe
  now passes 14 native tests plus warning-free Clippy; its new regression proves the
  candidate-output single-extent layout at qualities 1/50/100, dimensions 1×1,
  2×3, and 37×29, with transparent/partial/opaque alpha. The new pure independent
  extractor passes 4 tests and warning-free Clippy, and the candidate test invokes
  it successfully through a one-way test-only dependency.
  The new `libgav1` source-build producer's 7 Python unit tests pass, and its real
  two-clean-build run passed with 356,226 bounded log bytes, seven byte-identical
  public header snapshots, all 117 required C++ definitions per run, no warning or
  unused-CMake-variable log, and the expected 2,501,492-byte static archive hash.
- Decisions: The worker remains a path-free one-frame transport. The supervisor
  owns fresh process creation, exact stdin closure, limits, empty environment,
  namespace setup, and failure classification; the descriptor adapter owns only
  anchored runner/fixture opening. The then-14-source runner-build contract bound
  adapter. `libgav1` is the only current research candidate for a structurally
  disjoint AV1 decode; libheif/dav1d/libaom are not substitutes. The source-build
  producer binds a fixed Linux recipe and external archive/header snapshots before
  any future wrapper link. Nothing here produces an attestation or changes any
  promotion gate.
- Risks/blockers: The v2 fixture is empty and definition-incomplete; there is no
  structurally disjoint independent decoder, full corpus/result producer, semantic
  attestation, complete resource/parity/fuzz evidence, legal/notices/SBOM review,
  registry bridge, or four-target installed package evidence. The v4 native source
  bundle remains external and ephemeral at `/tmp/bg-avif-offline-builder-v4-final2-bounded.TA3kUo`.
  `docs/codec-qualification/independent-avif-decoder-research.md` records a
  `libgav1` research candidate and external archive identity. Its source-build
  report now exists, but it is not a toolchain-closed build report or a native
  decoder probe. The narrow container, resource, API-lifecycle, colour, and alpha
  contracts are ready for implementation, but their integer-colour evidence is not
  yet established. The independent extractor/wrapper/converter now run in-memory
  on retained candidate quality-1/80/100 smoke containers, but no descriptor binds
  those results, no frozen-matrix candidate-colour parity exists, and raw plane /
  receipt cross-binding plus all ordinary AVIF input coverage remain required.
- Next task: Qualify AVIF input and output independently — add the opt-in native
  `libgav1` callback wrapper bound to the sealed source-build report, then join the
  already-independent narrow extractor to descriptor-bound candidate output with
  deterministic color/alpha conversion and exact container/plane cross-binding.

## Latest handoff record — 2026-08-10

- Outcome: A Linux x64 diagnostic can now chain one accepted descriptor-bound AVIF
  encode response into a separately fixture-bound `libgav1` executable. The
  independent process re-parses the success frame, independently extracts/decodes
  primary and alpha, applies the project-owned fixed-point conversion, and returns
  a verified path-free RGBA frame bound to candidate-response/container/sample/
  plane/alpha identities. It persists nothing and does not add AVIF to the desktop
  application, release package, schema, picker, IPC, or model catalog.
- Files: `tools/codec-probes/avif-libgav1/Cargo.toml`,
  `tools/codec-probes/avif-libgav1/src/lib.rs`,
  `tools/codec-probes/avif-libgav1/src/main.rs`,
  `tools/codec-qualification/run_avif_case_supervisor_v2.py`,
  `tools/codec-qualification/run_avif_independent_join_v2.py`,
  `tools/codec-qualification/test_run_avif_independent_join_v2.py`,
  `tools/codec-qualification/validate_runner_build_manifest_v2.py`,
  `codecs/qualification/v2/runner-build-manifest.schema.json`,
  `docs/codec-qualification/libgav1-native-wrapper-contract.md`,
  `docs/codec-qualification/independent-avif-probe-contract.md`,
  `tools/codec-qualification/README.md`, `docs/research.md`, and `plan.md`.
- Verification: `pnpm install --frozen-lockfile`; desktop `check`, 66-test `test`,
  `build`, and `format:check`; `cargo fmt --all -- --check`; workspace Clippy with
  warnings denied; `cargo test --workspace`; and `cargo check -p
  bg-destroyer-desktop` all passed. The full codec suite passed 191 tests with three
  expected guarded skips, and the production-codec guard passed on Linux x64,
  Windows x64, macOS arm64, and macOS x64. The opt-in native wrapper passed Clippy
  and 10 tests (one path-explicit smoke intentionally ignored); a retained quality-1
  candidate response crossed the release independent executable and its 4,676-byte
  `BGDLGJ01` frame passed the Python verifier. No inference/model manifest changed,
  so the model runtime smoke was not rerun. The direct checked-in fixture-validator
  CLI was not used as evidence because it correctly rejects repository-contained
  fixture definitions; its external-root behavior is covered by the passing suite.
- Decisions: The new executable accepts only the independently reimplemented
  80-byte successful candidate response and emits only a 384-byte `BGDLGJ01` header
  plus RGBA. The descriptor parent is Linux-only, opens both candidate and
  independent executables through verified inherited FDs, uses a fresh empty-
  environment Bubblewrap network namespace with `no_new_privs` plus descriptor `RLIMIT_AS`, validates
  the return frame before forwarding it, and has no output path. The runner-build
  source closure is now exactly 15 roles and binds both launchers. This remains a
  diagnostic transport boundary, not a receipt or promotion path.
- Risks/blockers: No populated externally cached v2 fixture/descriptor binds the
  actual independent binary, so no real descriptor result, receipt, colour parity,
  hidden-RGB/transform evidence, fresh-process determinism matrix, or corpus result
  exists. V2 also requires named-human-approved license evidence for that external
  generator; none exists, and no synthetic approval may be created. The wrapper's source build is same-host diagnostic evidence; its eventual
  runner binary/recipe and Bubblewrap/prlimit host-tool identities still need a
  content-addressed external build record. Legal/notices/SBOM review, production
  entry-point fuzzing, complete resource testing, and installed packages on all four
  targets remain open. The candidate stays non-runnable and promotion-disabled.
- Next task: **Qualify AVIF input and output independently** — implement the
  content-addressed, two-clean-build record for the actual
  `bg-avif-libgav1-independent` executable and recipe, including sealed libgav1
  inputs, Rust/Cargo/tool identities, dependency/link inventory, sandbox facts, and
  reproducibility checks. Only a later named-human-approved external fixture may
  bind it and exercise the frozen size/quality/alpha matrix.

## Latest handoff record — 2026-08-10 (independent executable build)

- Outcome: The Linux x64 qualification lane now has a content-addressed,
  reproducibly built `bg-avif-libgav1-independent` executable. A future approved
  external fixture can bind this exact diagnostic verifier rather than a
  developer-local Cargo target. The desktop application still neither accepts nor
  produces AVIF, and no fixture, receipt, parity result, package support, or
  promotion state exists.
- Files: `tools/codec-qualification/build_libgav1_independent_runner_linux.py`,
  `tools/codec-qualification/test_build_libgav1_independent_runner_linux.py`,
  `tools/codec-probes/avif-libgav1/src/lib.rs`,
  `docs/codec-qualification/libgav1-independent-runner-build-contract.md`,
  `docs/codec-qualification/independent-avif-probe-contract.md`,
  `tools/codec-probes/avif-libgav1/README.md`,
  `tools/codec-qualification/README.md`, `docs/research.md`, and `plan.md`.
- Verification: The new six-test producer unit suite passes. Its external clean
  build at `/tmp/bg-libgav1-independent-runner-build.7V4N2q` passed: it snapshotted
  seven exact Rust/C inputs, offline-vendored and rehashed all 13 locked registry
  packages, ran release native tests/builds twice in fresh Bubblewrap network
  namespaces with empty environments and `no_new_privs`, and rechecked the sealed
  libgav1 source-build inputs before and after each run. Both copied executables
  are byte-identical at 2,526,552 bytes/SHA-256
  `b1d70686aa291d114d933639989eb4dbf6eae656616948b3c9996d8c7cc0aa85`; their
  dynamic inventory has no RPATH/RUNPATH or AVIF/libaom/dav1d/libheif dependency.
  The content-addressed report is
  `evidence/libgav1-independent-runner-build-report.a33736bb9379f3d8b7d278b3b0fe17a4f3d20f29a23723c9f156d775efea3085.json`.
  The full desktop/Rust/qualification/production-codec suites passed earlier in
  this checkpoint (desktop 66 tests; qualification 197 tests with three expected
  guarded skips). After the converter revision, the external native probe passed
  warning-free release Clippy, debug and release tests (11 pass/one intentional
  external-fixture skip), and its full 16,777,216-tuple independent-mapping hash
  test. Inference/model-manifest smoke remains inapplicable.
- Decisions: The build report is a separate `bgd-libgav1-independent-runner-build-linux-x64-v1`
  contract, not a candidate supervisor runner-build manifest. It binds only the
  seven compilable project files, a snapped/rehash-verified Cargo.lock vendor tree,
  sealed external libgav1 source-build inputs, tool identities, bounded logs,
  sandbox facts, and two clean artifacts. The report fixes all promotion claims
  false and records the host root as read-only-visible; vendored source evidence is
  stronger than ambient Cargo use but does not close the Rust/sysroot/linker or host
  filesystem closure. The independently written converter is now exposed only to
  the qualification boundary and frozen at
  `0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de` over the
  complete ordered Y/U/V domain; this is not candidate parity.
- Risks/blockers: The required v2 fixture is still absent and blocked on
  externally cached, named-human-approved license evidence for its independent
  generator; no synthetic approval or descriptor is permitted. The source-build,
  wrapper, and executable records are Linux same-host diagnostics only. Complete
  colour parity, transform/hidden-RGB/resource/fresh-process evidence, receipts,
  fuzzing, legal/notices/SBOM review, and four-target installed-package smokes are
  still unproven. Bubblewrap, `setpriv`, loader, Rust/sysroot, and linker inputs are
  identified but not a closed transitive toolchain.
- Next task: **Qualify AVIF input and output independently** — add the test-only
  candidate-libavif batch conversion bridge, then compare every 256³ tuple against
  `native::fixed_bt601_rgb8`, record the observed bound/tie behavior, and fail
  closed on a bound change. The independent mapping is already frozen at
  `0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`; this remains
  independent of the blocked human fixture-license review.

## Latest handoff record — 2026-08-10 (exhaustive candidate colour diagnostic)

- Outcome: The qualification lane now has a fixed, test-only candidate-libavif
  YUV444-to-RGB8 bridge and an external, content-addressed all-domain comparison
  with the independently written `libgav1` fixed-point converter. It covers every
  8-bit full-range Y/U/V tuple exactly once. The desktop application still neither
  accepts nor writes AVIF, and no fixture, receipt, release, or promotion state was
  added.
- Files: `tools/codec-probes/avif-libavif-aom/{src/lib.rs,native/avif_encode_shim.c,native/avif_encode_shim.h,README.md}`;
  `tools/codec-probes/avif-cross-binding/src/lib.rs`; `tools/codec-probes/avif-colour-parity/`;
  `tools/codec-qualification/run_avif_colour_parity.py`;
  `tools/codec-qualification/test_run_avif_colour_parity.py`;
  `docs/codec-qualification/{avif-colour-parity-contract.md,avif-colour-parity-runner-build-contract.md}`;
  and the matching `docs/research.md` / `plan.md` checkpoints.
- Verification: The feature-gated candidate native suite passes 15/15 tests and
  warning-free Clippy, in both debug and release. Missing opt-in and a one-byte
  tampered `libaom.a` both fail closed before compilation; the final harness has
  no RPATH/RUNPATH or dynamic AVIF/AOM/dav1d/libgav1/libheif lookup and defines
  `avifImageYUVToRGB`, `aom_codec_encode`, and `dav1d_open`. The release standalone
  harness built with the sealed v4 candidate static stack and sealed libgav1
  source-build inputs; warning-free harness Clippy passes. The 100-quality
  cross-binding rerun passes 2/2 and its shim-bound fingerprint is
  `6a1c402d68e694b2cf648ccfd4b149fd8660f0501ddf97e5014ea52828646748`.
  The new Python producer unit suite passes 4/4. Its external Bubblewrap/no-network run wrote
  `/tmp/bg-avif-colour-parity-record-final.A1wHUN/evidence/avif-colour-parity-run.4144728281914f3ee915bd20a5888eb85371ba7c75774c5b975a190bb8d5df19.json`.
  The 8,349,400-byte harness is SHA-256
  `0926df9c08c9d856f36ee886977ff192c628e218d538231b150112100073c98a`; its
  dynamic inventory has only `libstdc++`, `libm`, `libgcc_s`, `libc`, and the
  ELF loader, with no RPATH/RUNPATH or AVIF/AOM/dav1d/libgav1/libheif dependency.
  The full handoff suite passes: frozen pnpm install, desktop type check, 66-test
  frontend suite, build and format check; Rust format, warning-free workspace
  Clippy, workspace tests, and desktop check; 201 Python qualification tests with
  three expected guarded skips; both registry/fixture validators; four-target
  production-codec guard; and the ravif probe 6-test suite. Inference/model smoke
  and installed package checks remain inapplicable or unrun because no production
  model/codec release changed.
- Decisions: The bridge fixes 4096×4096, full-range YUV444, CICP 1/13/6,
  `avoidLibYUV=true`, RGB8, one thread, three 16,777,216-byte input planes, and one
  50,331,648-byte output buffer. It has no container parsing, caller dimensions, or
  production API. The canonical runner requires the independent baseline SHA-256
  `0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de` and accepts
  only maximum per-channel delta at most one. Record
  `4144728281914f3ee915bd20a5888eb85371ba7c75774c5b975a190bb8d5df19` observes
  candidate SHA-256 `cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`,
  first maximum `(20,78,178,G,1,2)`, and tie records `R [0,0,0,0]`,
  `G [474,25,449,0]`, `B [17408,0,17408,0]`.
- Risks/blockers: This is one same-host Linux conversion diagnostic, not arbitrary
  AVIF colour management, ICC/wide-gamut, transform, hidden-RGB, alpha, independent
  container/decode, fresh-process fixture, fuzzing, legal/notices/SBOM, or package
  evidence. The required external fixture remains blocked on named-human license
  approval; do not synthesize one. Rust/sysroot/linker, loader, Bubblewrap, and
  same-user check/use intervals remain outside the asserted transitive closure.
- Next task: **Qualify AVIF input and output independently** — implement the
  content-addressed, two-clean-build record for the exact standalone
  `bg-avif-colour-parity` harness, binding both sealed native source-build inputs
  and the vendored Rust dependency tree according to
  `avif-colour-parity-runner-build-contract.md`. Return to descriptor-bound raw
  plane/container cross-binding only when an externally cached,
  named-human-approved fixture exists.

## Latest handoff record — 2026-08-10 (colour-parity harness build record)

- Outcome: No desktop behavior changed. The Linux x64 qualification lane can now
  reproducibly build the exhaustive `bg-avif-colour-parity` harness from the
  sealed candidate and independent native roots, then bind a real exhaustive run
  to that rebuilt binary. This is diagnostic-only evidence; AVIF remains absent
  from the application, schema, pickers, IPC, packages, and production dependency
  graph.
- Files: `tools/codec-qualification/build_avif_colour_parity_runner_linux.py`,
  `tools/codec-qualification/test_build_avif_colour_parity_runner_linux.py`,
  `docs/codec-qualification/avif-colour-parity-runner-build-contract.md`,
  `docs/codec-qualification/independent-avif-probe-contract.md`,
  `docs/research.md`, `plan.md`, and `HANDOFF.md`.
- Verification: The new source-bound producer suite passes 8/8. External clean
  evidence is `/tmp/bg-avif-colour-parity-runner-build.pGi61d`, report
  `evidence/avif-colour-parity-runner-build-report.f30b5d0ee35287cfa2007a2300c6b3fa358c4c432c1883e0e51a2041baf68c38.json`
  (54,478 bytes). It offline-vendored/rehashed 13 locked packages, ran two fresh
  network-unshared, empty-environment, `no_new_privs` release test/build jobs,
  rechecked both sealed native roots before and after each run, and reproduced
  mode-`0500` harness SHA-256
  `4d2ce1e4e899f4fcfcbdf89f4d3811dbd3856446e0d6725f20146c39a1dde1ba` /
  8,349,408 bytes. Both inventories have no RPATH/RUNPATH or dynamic
  AVIF/AOM/dav1d/libgav1/libheif dependency and define `avifImageYUVToRGB`,
  `aom_codec_encode`, and `dav1d_open`. The rebuilt harness passed the bounded
  exhaustive run at `/tmp/bg-avif-colour-parity-run.2Q2ZGP`, report
  `evidence/avif-colour-parity-run.5a363ad3e9acc0ec39a1414a246daf06ef8781e27821dc976f1e770e168a02c6.json`:
  16,777,216 tuples, maximum channel delta 1, candidate SHA-256
  `cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, and
  independent SHA-256
  `0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`.
  Required handoff checks also passed: frozen pnpm install; desktop check, build,
  format, and 66-test suite; Rust format, warning-free workspace Clippy, workspace
  tests, and desktop check; 209 qualification tests with three expected guarded
  skips; registry and fixture validators; four-target production-codec guard; and
  ravif format, warning-free Clippy, and 6-test suite. Inference/model smoke and
  installed package smokes were not run because no production model, manifest, or
  release codec changed.
- Decisions: The producer snapshots exactly 15 project inputs before opening
  registry/native artifacts; vendors with a checked Cargo.lock; fixes virtual paths;
  records relative artifact paths; hard-links rather than replaces the canonical
  report; and rejects native input mutation, unresolved codec symbols, dynamic
  codec libraries, non-identical clean outputs, and a Rustup symlink masquerading
  as a toolchain. The successful record uses the concrete Rust 1.97.1 toolchain,
  not `/usr/bin/cargo`. All fixture, receipt, release, and promotion claims remain
  false.
- Risks/blockers: The record is same-host Linux diagnostic evidence only. Rust,
  sysroot, linker, loader, Bubblewrap, and host-filesystem closure remain unproven;
  this says nothing about arbitrary AVIF ICC/wide-gamut/transforms/alpha, an
  independent container decode, fuzzing, legal/notices/SBOM review, or four-target
  installed packages. The external fixture remains blocked on named-human-approved
  license evidence; do not synthesize it.
- Next task: **Qualify AVIF input and output independently** — make
  `run_avif_colour_parity.py` consume a validated
  `bgd-avif-colour-parity-runner-build-linux-x64-v1` report and its relative,
  rehashed harness artifact instead of accepting an arbitrary `--harness` path.
  Keep this a Linux-only diagnostic and every fixture/receipt/release/promotion
  claim false.

## Latest handoff record — 2026-08-10 (record-bound colour-parity consumer)

- Outcome: No desktop behavior changed. The Linux x64 diagnostic now accepts only
  a canonical, current-source-bound two-clean `bg-avif-colour-parity` runner-build
  root, rather than an arbitrary executable. It rejects report, producer, source,
  native-artifact, dynamic-link, or required-static-symbol drift before running and
  again after running. AVIF remains absent from the application, schema, picker,
  IPC, package, and production dependency graph.
- Files: `tools/codec-qualification/{build_avif_colour_parity_runner_linux.py,run_avif_colour_parity.py,test_build_avif_colour_parity_runner_linux.py,test_run_avif_colour_parity.py}`;
  `docs/codec-qualification/{avif-colour-parity-contract.md,avif-colour-parity-runner-build-contract.md,independent-avif-probe-contract.md}`;
  `tools/codec-qualification/README.md`; `docs/research.md`; `plan.md`; and this
  `HANDOFF.md`.
- Verification: The focused producer/consumer suite passes 17/17. The rebuilt
  external two-clean runner root is
  `/tmp/bg-avif-colour-parity-runner-build-bound.mJpZLh`, report
  `evidence/avif-colour-parity-runner-build-report.fec9d62d982e59b05638ee909e089baee7b2baab12d81610984ab137c1b2423e.json`
  (54,684 bytes); its identical mode-`0500` harnesses are 8,349,408 bytes at
  SHA-256 `4d2ce1e4e899f4fcfcbdf89f4d3811dbd3856446e0d6725f20146c39a1dde1ba`.
  The record-bound exhaustive run passed at
  `/tmp/bg-avif-colour-parity-record-bound.STpUin`, report
  `evidence/avif-colour-parity-run.a52059eea5a05b70a842962de7824e4f718a309b107b31603dbb74b5bce1378a.json`
  (5,978 bytes): all 16,777,216 tuples, candidate stream
  `cacbcad3a3460992d45bc5b7b4330769f3486adab12e8661f30f938fe7601f03`, independent
  stream `0ba8336eb8688d01b4eaaae86c589ba9f005852be000ce53787cc889283292de`, and
  maximum channel delta one. `pnpm install --frozen-lockfile`; desktop `check`,
  66-test `test`, `build`, and `format:check`; `cargo fmt --all -- --check`;
  warning-free workspace Clippy; `cargo test --workspace`; and `cargo check -p
  bg-destroyer-desktop` all pass. The full qualification suite passes 214 tests
  with three expected guarded external-evidence skips; registry and fixture
  validators pass; the production-codec guard passes for Linux x64, Windows x64,
  macOS arm64, and macOS x64; and ravif format, warning-free Clippy, and its
  6-test suite pass. The real-model runtime smoke and installed package smokes were
  skipped: no model, manifest, production codec, or release package changed.
- Decisions: The runner-build producer now content-addresses the shared
  bounded-command helper in addition to its driver and contract. The consumer
  requires a sole canonical report, validates the exact two-run production recipe
  and current source closure, rehashes both artifacts with mode checks, and records
  only a report-relative clean-1 harness binding. `readelf` and both dynamic and
  defined-symbol `nm` inventories are freshly recomputed with bounded output;
  defined symbols use a 2 MiB cap because the static binary's legitimate full
  inventory exceeds the ordinary dynamic-inventory cap. Every fixture, receipt,
  release, and promotion claim remains false.
- Risks/blockers: This remains same-host Linux diagnostic evidence, not arbitrary
  AVIF colour management, independent container/decode parity, transform,
  hidden-RGB, alpha, resource/fresh-process fixture evidence, fuzzing,
  legal/notices/SBOM review, or four-target installed-package evidence. The next
  descriptor-bound raw-plane/container cross-binding requires an externally cached
  fixture with named-human-approved license evidence; none is available, and no
  synthetic approval or substitute fixture may be created. Rust/sysroot/linker,
  loader, Bubblewrap, and same-user check/use closure also remain unproven.
- Next task: **Qualify AVIF input and output independently** — after the required
  externally cached, named-human-approved fixture exists, bind its exact container,
  raw planes, independent receipt, and this record-bound runner into the v2
  descriptor/result contracts. Until then, retain AVIF as diagnostic-only and do
  not widen the release surface.

## Latest handoff record — 2026-08-10 (product-quality pivot and Linux AppImage)

- Outcome: The removal UI now asks for the image type before the exact engine:
  `Photo or product` chooses the catalog-default AI model, and `Logo, text, or
  graphic` chooses the built-in Graphics & Text method. A fresh standalone Linux
  AppImage is available at `~/Desktop/BG-Destroyer-9000.AppImage`; it
  embeds the frontend and does not use the localhost development server. The
  requested `111.png` and Ranger-photo outputs are saved beside their inputs as
  `111_graphics_text_no_bg.png` and
  `2026-ford-ranger-supercrew-pickup-2_bgd_no_bg.png`.
- Files: `apps/desktop/src/App.tsx`, `apps/desktop/src/styles.css`,
  `apps/desktop/src/App.test.tsx`, `plan.md`, and `HANDOFF.md`. The briefly added
  AVIF fuzz-target scaffold was removed completely when product work was
  reprioritized; it is not part of this checkpoint.
- Verification: The exact private 771×302 graphics regression passed and its alpha
  mask visibly retains all three text regions and both horizontal rules. The
  Ranger image was processed through the production Rust U²-Net pipeline; its
  alpha retains the vehicle but shows the known portable-model fringe near the
  bed/ground. Frontend format checking and all 66 tests pass. The production UI
  build passed, and `NO_STRIP=1` produced the 108,124,664-byte AppImage at SHA-256
  `69ef886b2a2cfd643ccf397e640aff47a3cba3f022931c84bf81ae3a538699e4`.
  A direct eight-second launch remained open without a localhost error; only the
  host's unrelated missing-IBus warning appeared. The full Rust/qualification
  suite passed immediately before this frontend-only patch and was not repeated.
  Windows and macOS packages were not built on this Linux host.
- Decisions: Source type is an explicit user choice, not silent image
  classification. The exact catalog selector remains visible for future qualified
  models, and selecting either shortcut clears stale download progress. Graphics
  & Text remains opt-in for border-estimated flat/gradient artwork and retains its
  border-touching/low-contrast warning. The normal `build:linux` command already
  fixes `NO_STRIP=1`; this is required on the rolling-release host because the
  cached linuxdeploy strip cannot parse modern `.relr.dyn` sections.
- Risks/blockers: U²-Net Portable produces a soft, imperfect vehicle edge and a
  small background fringe on the Ranger sample. Better photo quality still
  requires a model that passes the existing provenance, CPU, memory, parity,
  license, and platform gates; no unqualified model was exposed. The AppImage is
  an unsigned local Linux build, not a signed cross-platform release.
- Next task: **Promote multiple AI background models only through section 2** —
  focus engineering on a visibly better photo model and its real production-Rust
  quality/resource gate, using the Ranger sample as private diagnostic evidence;
  stop extending AVIF qualification unless it directly unblocks the product.

## Latest handoff record — 2026-08-10 (Balanced-model fail-closed preflight)

- Outcome: BEN2 cannot now reach an export, runtime, benchmark, private-image, or
  showcase experiment. A standard-library preflight validates an immutable
  candidate snapshot, pinned policy and catalog references, ordered gate states,
  and future content-addressed evidence. BEN2 is recorded as
  `blocked-before-export` at `checkpoint-redistribution-rights`; requesting export
  eligibility returns exit code 3. The desktop engine list and release manifest are
  unchanged.
- Files: `models/preflight/balanced-v1/policy.json`,
  `models/preflight/balanced-v1/ben2-base.json`,
  `tools/model-preflight/validate_balanced_preflight.py`,
  `tools/model-preflight/test_validate_balanced_preflight.py`,
  `tools/model-preflight/README.md`, `models/candidates.json`,
  `docs/research.md`, `plan.md`, `.github/workflows/ci.yml`, and this handoff.
- Verification: `pnpm install --frozen-lockfile`; desktop `check`, 67-test `test`,
  `build`, and `format:check`; `cargo fmt --all -- --check`; warning-free workspace
  Clippy; `cargo test --workspace`; and `cargo check -p bg-destroyer-desktop` all
  passed. The complete codec suite passed 214 tests with three expected guarded
  external-evidence skips; registry/fixture validators, every-target production
  codec guard, and the ravif format/Clippy/6-test suite passed. The new preflight
  suite passes five tests, its normal validation reports the BEN2 block, and its
  export-permission command fails with the expected exit code. Private and real
  model smoke tests remain skipped because no production inference behavior or
  manifest changed; Windows/macOS package builds were not run on this Linux host.
- Decisions: The code MIT text is not treated as automatic redistribution approval
  for a separate weight. The upstream statement that BEN2 used DIS5K and a
  proprietary 22K-image set requires an independent named training-data review.
  A fully passed preflight permits full parity work only; it cannot add a runtime
  artifact, release-manifest entry, UI engine, or package claim. The exact policy
  requires the defined 3 GiB host budget, private-banner preservation, and 20
  distinct raw-alpha strength-50 procedural cases, so one showcase cannot advance a
  candidate.
- Risks/blockers: A named written checkpoint-redistribution disposition is absent,
  and the corresponding proprietary-training-data review is not approved or run.
  Owner: model-license-review. Action: obtain both named written dispositions or
  retain BEN2's rejection and watch only for first-party S2DiNet artifacts with
  immutable source/weight and usable licensing. Hosted CI has not run the new job.
- Next task: **Replace coarse progress constants with timed stages and batch ETA;
  keep progress monotonic and never report 100% before atomic persistence.** This
  is the earliest unblocked concrete `plan.md` checkbox; the next model-parity task
  remains blocked because no candidate survives preflight.

## Latest handoff record — 2026-08-10 (truthful timed batch progress)

- Outcome: Active items now display actual pipeline stages—decode, preprocess,
  inference, alpha work, resize, encode, and atomic persistence—with elapsed time.
  The queue no longer invents 10/35/85-percent milestones. Batch ETA calibrates
  after the first atomically saved output, then uses completed-image timing from
  the current batch. A progress bar cannot display 100 until every item completed
  an atomic output write; mixed terminal batches remain capped at 99%.
- Files: `crates/bg-core/src/lib.rs`, `crates/bg-inference/src/lib.rs`,
  `crates/bg-io/src/lib.rs`, `crates/bg-pipeline/src/lib.rs`,
  `apps/desktop/src-tauri/src/lib.rs`, `apps/desktop/src/App.tsx`,
  `apps/desktop/src/styles.css`, `apps/desktop/src/types.ts`,
  `apps/desktop/src/format.ts`, their focused tests, `plan.md`, and this handoff.
- Verification: `pnpm install --frozen-lockfile`; desktop `check`, 68-test
  `test`, `build`, and `format:check`; `cargo fmt --all -- --check`; warning-free
  workspace Clippy; `cargo test --workspace`; and `cargo check -p
  bg-destroyer-desktop` all pass. The pipeline regression verifies ordered
  decode/encode/persist events and nondecreasing elapsed time. The complete codec
  suite passes 214 tests with three expected guarded external-evidence skips;
  registry/fixture validators, every-target production codec guard, and ravif
  format/Clippy/6-test suite pass. Private/model-runtime tests remain
  environment-gated and were not enabled; Windows/macOS packages were not built on
  this Linux host.
- Decisions: Progress events are stage timestamps with zero in-progress percent,
  not duration guesses. `write_image_atomic_with_progress` reports persistence only
  after encoding, flushing, syncing, and reading the temporary output size, just
  before its atomic final-name operation. ETA never uses the private image, a
  model-download time, or a previous batch's timing.
- Risks/blockers: First-image ETA is intentionally unavailable while the app has
  no saved-item timing sample. ONNX inference is still non-interruptible; Stop
  remains “after current image.” Hosted target packages are unverified.
- Next task: **Add an ORT run-termination handle so cancellation can interrupt
  the current inference safely. Until this lands, retain the exact “stop after
  current image” wording.** This is the earliest unblocked concrete `plan.md`
  checkbox after timed progress; quality-model parity remains blocked.

## Latest handoff record — 2026-08-10 (active ONNX cancellation)

- Outcome: `STOP BATCH` now cancels queued work and requests interruption of the
  active ONNX Runtime invocation. A cancelled image produces no output and is
  reported as cancelled, not failed; remaining queue items are cancelled. The
  runtime test proves this against the verified U²-Net graph while it is active.
- Files: `crates/bg-inference/src/lib.rs`,
  `crates/bg-inference/tests/runtime_smoke.rs`, `crates/bg-pipeline/src/lib.rs`,
  `apps/desktop/src-tauri/src/lib.rs`, `apps/desktop/src/App.tsx`,
  `docs/research.md`, `.github/workflows/ci.yml`, `plan.md`, and this handoff.
- Verification: `pnpm install --frozen-lockfile`; desktop `check`, 68-test
  `test`, `build`, and `format:check`; `cargo fmt --all -- --check`; warning-free
  workspace Clippy; `cargo test --workspace`; and `cargo check -p
  bg-destroyer-desktop` all passed. The verified U²-Net smoke and new active-run
  termination smoke both passed on Linux x64 using
  `/tmp/bg-destroyer-u2netp.onnx`. The complete codec suite passed 214 tests with
  three expected external-evidence skips; registry/fixture validators,
  every-target production codec guard, and ravif format/Clippy/6-test suite passed.
  Private regressions remain environment-gated; Windows/macOS package tests require
  their native hosts.
- Decisions: A batch gets a fresh, never-reset `InferenceCancellation` token.
  It stores the cancellation state before forwarding ORT's `RunOptions::terminate`
  to only the currently registered `Session::run_with_options` handle. RAII removes
  that handle when the run returns. Post-inference cancellation is checked before
  subsequent production stages; decode, resize, and encoding are still bounded
  non-ORT stages rather than falsely advertised as asynchronously interruptible.
- Risks/blockers: The current direct cancellation proof is Linux x64 only. The
  CI workflow will exercise it using the pinned model, but hosted and installed
  Windows/macOS evidence remains required by the release plan. A stop arriving
  after encoding has begun may let that already-started atomic write finish.
- Next task: **Add resumable model downloads with an ETag/revision guard, while
  retaining full size/hash verification before install. Add concurrent-download
  locking across two app processes.**

## Latest handoff record — 2026-08-10 (resumable verified model downloads)

- Outcome: Interrupted first-use model downloads now resume when—and only when—the
  saved partial is bound to the same model URL, SHA-256, byte size, and strong ETag.
  A changed validator or malformed range response discards the partial and starts
  fresh. Concurrent application processes hold one model-specific OS advisory lock,
  so one process downloads while the other verifies the completed cache. Final
  installation remains sync + full size/hash verification + no-clobber persistence.
- Files: `crates/bg-inference/src/lib.rs`, `docs/research.md`, `plan.md`, and this
  handoff. No dependency or release-manifest changes were required.
- Verification: `pnpm install --frozen-lockfile`; desktop `check`, 68-test `test`,
  `build`, and `format:check`; `cargo fmt --all -- --check`; warning-free workspace
  Clippy; `cargo test --workspace`; and `cargo check -p bg-destroyer-desktop` all
  passed. The verified U²-Net runtime and active-run cancellation smoke tests passed
  on Linux x64. The complete codec suite passed 214 tests with three expected
  external-evidence skips; registry/fixture validators, all-target production codec
  guard, and ravif format/Clippy/6-test suite passed. Windows/macOS packaged tests
  remain native-host work.
- Decisions: The sidecar is strict, atomic JSON and contains no user image data.
  Weak/missing ETags never authorize resume. The standard-library file lock is held
  across cache verification, HTTP transfer, artifact verification, and final
  no-clobber persistence; it releases automatically on process exit. An incomplete
  response without a strong ETag may finish, but is intentionally discarded on a
  later retry rather than resumed unguarded.
- Risks/blockers: Cross-platform behavior uses Rust's portable file-lock API but
  still needs installed Windows/macOS package smoke. CPU thread benchmarking is
  blocked by the absence of a quality model that passes the section-2 CPU gate;
  do not benchmark/promote the rejected General Lite or BEN2. Release signing,
  notarization, SBOM, and platform package evidence remain external release work.
- Next task: **Add keyboard-first queue selection/removal/retry, visible focus
  validation, screen-reader live announcements that do not spam per-percent
  progress, and 200% zoom tests at the minimum window size.** This is the earliest
  independent unblocked checkbox after the CPU-thread/accelerator items, which are
  blocked by the quality-model gate.

## Latest handoff record — 2026-08-10 (cancellation publication hardening)

- Outcome: Stopping during decode, resize, or encoding can no longer publish a
  newly completed output. The current non-interruptible CPU stage may finish
  locally, but cancellation is checked after each stage and once more after the
  sibling temporary is encoded and synced, immediately before atomic rename.
  A rejected temporary is dropped with no final file.
- Files: `crates/bg-io/src/lib.rs`, `crates/bg-pipeline/src/lib.rs`, their unit
  tests, `docs/research.md`, `plan.md`, and this handoff.
- Verification: Warning-free workspace Clippy; `cargo fmt --all -- --check`;
  `cargo test --workspace` (including the new I/O temporary-cleanup and pipeline
  cancellation tests); and `cargo check -p bg-destroyer-desktop` passed. Frontend
  check/tests/build/format, live-model termination smoke, and the full codec suite
  were already clean in the immediately preceding handoff. Windows/macOS package
  tests remain native-host work.
- Decisions: `write_image_atomic_with_progress` now accepts a fallible
  pre-persist guard. It runs only after successful encode/flush/sync/size read and
  before either final persistence operation. `IoError::PersistAborted` is an
  internal publication veto that the production pipeline maps to typed
  `PipelineError::Cancelled`; it never becomes a user-visible failed item.
- Risks/blockers: A cancellation cannot preempt CPU decode, resize, or encoder
  internals, but it cannot produce a final output once observed. The remaining
  cancellation evidence blocker is target-native package smoke on Windows and both
  macOS architectures; owner: release engineering, action: run the existing
  packaged smoke harness after the package task is implemented.
- Next task: **Add resumable model downloads with an ETag/revision guard, while
  retaining full size/hash verification before install. Add concurrent-download
  locking across two app processes.**

## Latest handoff record — 2026-08-10 (keyboard-first accessible queue)

- Outcome: Queue work is now usable without a mouse. Arrow keys/Home/End select a
  row, Delete/Backspace removes it, `R` retries terminal work, and Enter opens a
  stable completed result. The same shortcuts are present in hover hints. A visible
  electric focus/selection treatment survives the dense workbench, and a separate
  polite live region announces queue changes and terminal outcomes without speaking
  stage or per-percent progress. At 200% zoom from the 1020×720 native minimum,
  the compact fixed shell retains the command bar and confines overflow to the
  queue or an open drawer rather than the document.
- Files: `apps/desktop/src/App.tsx`, `apps/desktop/src/App.test.tsx`,
  `apps/desktop/src/styles.css`, `plan.md`, and this handoff.
- Verification: `pnpm install --frozen-lockfile`; desktop `check`, 71-test `test`,
  `build`, and `format:check`; `cargo fmt --all -- --check`; warning-free workspace
  Clippy; `cargo test --workspace`; and `cargo check -p bg-destroyer-desktop` all
  passed. The verified U²-Net runtime and active-run cancellation smokes passed on
  Linux x64. Codec qualification passed 214 tests with three expected
  external-evidence skips; registry/fixture validators, the four-target production
  codec guard, and ravif format/Clippy/6-test suite passed. Windows/macOS packaged
  UI and accessibility checks remain native-host work.
- Decisions: Queue rows use roving focus within a semantic list while retaining
  reachable nested action buttons. Completion is announced only after a terminal
  Rust event; intermediate processing events cannot enter the live region. The
  compact breakpoint is explicitly `max-width: 540px` or `max-height: 380px`, the
  effective CSS viewport of the minimum native window at 200% zoom.
- Risks/blockers: The next quality model remains blocked by the documented
  preflight/provenance gates; CPU threading and accelerators must not start before
  it passes. Hosted Windows/macOS package, high-zoom assistive-technology, signing,
  notarization, SBOM, and installed-package smoke evidence remain external release
  work.
- Next task: **Persist non-sensitive preferences (naming template and numbering,
  collision policy, output format/codec options, resize settings, model choice, and
  provider choice) in the platform config directory. Never retain recent input
  paths without an explicit opt-in.**
