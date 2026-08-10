# AVIF single-case qualification supervisor

This qualification-only package is the Linux x64 process boundary around one
`avif-case-worker` invocation. It is outside the production Cargo workspace. It
does not add AVIF to the desktop, IPC, picker, schema, or release dependency graph.

**Status: one descriptor-bound diagnostic case, not a corpus runner.** The
`native-supervisor` feature builds `bg-avif-case-supervisor` only when the
supervisor sentinel, the worker/probe sentinels, exact combined profile, and Linux
host/target pair are present. It always spawns `/proc/self/exe --worker`; neither
the CLI nor the Rust API accepts an image path, worker path, helper path, caller
environment, or working-directory choice.

## Process boundary

The outer command accepts only canonical `--decode` or `--encode` terms, a declared
stdin length, timeout, and address-space limit. It uses the worker's streaming
request writers, requires exact fixture EOF, validates the one worker response, and
copies only that validated frame to stdout. Bad fixture length/trailing data,
timeout, signal, broken pipe, sandbox error, or malformed response fails the whole
invocation; it is never rewritten as a candidate rejection.

The fresh worker starts with an empty environment and `/` as its working directory.
Before native codec work it installs a parent-death `SIGKILL`, `RLIMIT_AS`, a private
user and network namespace, explicit single-entry uid/gid maps, and
`PR_SET_NO_NEW_PRIVS`. The supervisor does not call a system sandbox helper or use
an optional system codec. This Linux diagnostic establishes the local process
mechanism only; it is not installed-package, multi-target, independent-decoder, or
promotion evidence.

`../../codec-qualification/run_avif_case_supervisor_v2.py` is the narrow descriptor
adapter. It first calls `validate_run_v2.load_descriptor`, opens the exact runner
binary and fixture from its anchored handles, runs the inherited runner descriptor,
and retains no output artifact. A v2 result attestation still requires a reviewed
full corpus executor and the complete fixture/output contracts.

## Local verification

The default domain library has no native dependency:

```bash
CARGO_TARGET_DIR=/tmp/bg-avif-case-supervisor-target \
  cargo fmt --manifest-path tools/codec-probes/avif-case-supervisor/Cargo.toml -- --check
CARGO_TARGET_DIR=/tmp/bg-avif-case-supervisor-target \
  cargo clippy --manifest-path tools/codec-probes/avif-case-supervisor/Cargo.toml \
  --offline --locked --all-targets -- -D warnings
CARGO_TARGET_DIR=/tmp/bg-avif-case-supervisor-target \
  cargo test --manifest-path tools/codec-probes/avif-case-supervisor/Cargo.toml \
  --offline --locked
```

For the native feature, use the full ambient-variable-clearing map and the external
combined-stack artifact mapping in `HANDOFF.md`, adding:

```bash
BG_DESTROYER_AVIF_CASE_SUPERVISOR=qualification-only \
CARGO_TARGET_DIR=/tmp/bg-avif-case-supervisor-native-target \
  cargo test --manifest-path tools/codec-probes/avif-case-supervisor/Cargo.toml \
  --features native-supervisor --offline --locked -- --nocapture
```

The process tests prove the outer supervisor's ambient environment cannot reach the
worker and that a trailing fixture byte is a supervisor failure. Run the v2 launcher
test with `BG_DESTROYER_AVIF_CASE_SUPERVISOR` set to the built binary to exercise a
descriptor-bound typed rejection through the real sandbox.
