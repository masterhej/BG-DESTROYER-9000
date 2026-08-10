# bg-qualification

This non-Tauri CLI exports the exact final alpha plane produced by
`bg-inference`; it does not contain another image decoder, preprocessor, resize, or
inference implementation.

The runner has two commands:

```text
bg-qualification describe-build OUTPUT_JSON
bg-qualification RUN_DESCRIPTOR MODEL_CONTRACT MODEL_ARTIFACT CORPUS_CACHE OUTPUT_DIRECTORY
```

Run `describe-build` with the exact executable that will perform qualification.
It atomically writes runner-build-manifest v1, which records and content-addresses
that executable and records its embedded source revision, Rust target/profile/compiler,
queried ONNX Runtime version and build information, `ort` binding/API identity,
explicit CPU execution-provider selection, CPU arena setting, graph optimization,
resolved thread count, linkage, and embedded runtime-source/build metadata. Generate
this manifest only after the runner bytes are final; stripping or signing the binary
changes its identity.

The run descriptor is schema v2. It binds the runner build manifest, corpus root
manifest, every input, candidate runtime contract, ONNX artifact, metric protocol,
and producer revision. The self-contained bundle also carries every root-bound
catalog, metric contract, and exact-alpha registry. The runner verifies those
identities against itself and the linked runtime, derives each selected input from
the bound corpus metadata, executes cases sequentially at strength 50 on ORT 1.28.0
CPU, continues after per-case errors, and atomically writes raw `uint8` planes,
prediction-index v2, and run-report v2. The output directory must be new or empty;
evidence is never overwritten.

`run-descriptor.schema.json`, `runner-build-manifest.schema.json`,
`prediction-index.schema.json`, and `run-report.schema.json` document the closed
interchange. Descriptor v2 pins
producer version `0.1.0`, preprocessing `bg-inference-oriented-rgb-v2`,
postprocessing `bg-inference-final-alpha-u8-v1`, and the strength-50 execution
profile. Preprocessing v2 makes the model input resize part of the model contract:
the oriented image is converted to 8-bit RGB before either `lanczos3-u8` or
`bilinear-u8` resizing. Its corpus-manifest and runner-manifest paths are safe paths
relative to the descriptor directory; case inputs are safe paths relative to the
external corpus cache. Cases must be unique and sorted by ID so the emitted index is
deterministic.

The prediction directory retains exact runner evidence at
`runner/bg-qualification-runner.bin` and
`runner/runner-build-manifest.json`. The index pins both identities plus the target,
profile, compiler, queried runtime/provider/session configuration, model, contracts,
and every output plane. The evaluator independently re-hashes the retained files and
cross-checks the build manifest against index provenance. Baseline and candidate
indexes must identify the same exact runner and resolved runtime configuration.

## Evidence-bearing builds

Build-time provenance is fail-closed. `BG_DESTROYER_BUILD_REVISION` must be the
lowercase 40- or 64-hex immutable application revision. Runtime provenance must set
all of these together:

```text
BG_DESTROYER_ORT_SOURCE_KIND
BG_DESTROYER_ORT_SOURCE_LOCATOR
BG_DESTROYER_ORT_SOURCE_REVISION
BG_DESTROYER_ORT_SOURCE_SHA256
BG_DESTROYER_ORT_BUILD_FLAGS
BG_DESTROYER_ORT_LINKAGE=static
```

The source revision must agree with the `git-commit-id` queried from the linked
runtime. The SHA-256 identifies the source/archive named by the source kind and
locator. Qualification currently accepts only static linkage for bound runtime
evidence because the content-addressed executable must also bind the runtime bytes.

Omitting `BG_DESTROYER_BUILD_REVISION` creates an `unbound-development` producer
with the reserved forty-zero revision. Omitting the complete runtime provenance set
creates an `unbound-development` runtime with `unrecorded-development` linkage.
These modes deliberately support diagnostics, but neither is promotion-eligible.
Promotion additionally requires a `release` profile runner, a release-eligible
corpus, passing numeric and human-review gates, and every remaining model gate in
`AGENTS.md` and `plan.md`.

`run-report.json` distinguishes a full corpus run from a selected subset and reports
producer/runtime binding independently. Release qualification must run on an
isolated host where the finalized runner, descriptor bundle, model, and corpus cache
are immutable for the duration. Pre/post-use hash checks detect ordinary changes;
they are not a substitute for isolation against a same-user process replacing paths
between checks.

Candidate contracts under `models/qualification/` are qualification-only and are
not release-runnable model entries.
