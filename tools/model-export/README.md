# BiRefNet model-export pipeline

This directory qualifies the exact `ZhengPeng7/BiRefNet_lite-matting` revision recorded in `sources.json`. It is development tooling only: Python is never bundled with the application and production inference remains in-process Rust.

The export contract is deliberately fixed:

- source revision `99c33412e3f58e1f33187abdc8c435c645243690`
- FP32 ONNX, opset 17, no external tensor-data files
- `input_image` FP32 NCHW `[1,3,1024,1024]`
- `alpha` FP32 NCHW `[1,1,1024,1024]`
- final decoder prediction only, with sigmoid inside the graph
- CPU export and validation with deterministic algorithms and one thread
- ONNX Runtime 1.28 CPU parity before an artifact is installed

An export is evidence, not a released model. Do not copy it to `models/manifest.json` until every quality, license, and four-platform runtime gate in the root `plan.md` passes.

## Locked host workflow

Install [uv](https://docs.astral.sh/uv/) 0.11.18, then run from this directory:

```bash
uv sync --frozen
uv run python fetch_sources.py --output-dir sources
uv run python -m unittest discover -s tests -v
uv run python export_birefnet.py \
  --source-dir sources \
  --output artifacts/export-1.onnx \
  --report reports/export-1.json
```

`fetch_sources.py` is the only networked step. Every file is selected by an immutable revision and must match its recorded byte size and SHA-256. Export sets Hugging Face and Transformers to offline mode before it loads the model's hash-verified local custom code.

Run a second clean export under the same environment and require byte identity:

```bash
uv run python export_birefnet.py \
  --source-dir sources \
  --output artifacts/export-2.onnx \
  --report reports/export-2.json
uv run python verify_reproducibility.py \
  --first artifacts/export-1.onnx \
  --second artifacts/export-2.onnx \
  --report reports/reproducibility.json
```

The verifier reports a metadata-stripped canonical graph hash for diagnosis, but it fails unless the original files have exactly the same size and SHA-256.

## Golden-set parity

The Python parity command is an exporter diagnostic, not the production qualification path. It applies EXIF orientation with Pillow and a fixed bilinear stretch, while the Rust application currently owns production decode, resizing, ORT execution, and postprocessing. Do not claim production parity from this command or duplicate the production implementation in Python.

```bash
uv run python parity_birefnet.py \
  --source-dir sources \
  --model artifacts/export-1.onnx \
  --input /absolute/path/to/portrait.jpg \
  --input /absolute/path/to/landscape.png \
  --report reports/golden-parity.json
```

With no `--input`, the tool runs zero, ramp, and seeded-noise diagnostic tensors. These smoke cases do not replace the required licensed 60-image golden set.

## Golden corpus and quality reports

The checked-in corpus is metadata-only. Its media is generated or downloaded to a
cache that must be disjoint from the repository:

```bash
uv run python golden_corpus.py validate --mode development
uv run python golden_corpus.py materialize \
  --cache-root /absolute/external/bg-destroyer-golden-v1 \
  --contact 'mailto:<replace-with-your-real-maintainer-address>'
uv run python golden_corpus.py verify \
  --cache-root /absolute/external/bg-destroyer-golden-v1
uv run python golden_corpus.py audit-repository
```

Use `--offline` after the hash-pinned cache is warm. A host marked
`requires_contact` is never contacted unless `--contact` contains an explicit
`mailto:` address or credential-free HTTPS contact page. HTTP 429 stops with the
server's retry guidance; the tool does not hammer or bypass the limit.
Reserved example domains are rejected: replace the placeholder with a real,
monitored maintainer contact before fetching.

`quality/golden/v1/manifest.json` pins independently reviewable catalog fragments
and the executable metric contract by SHA-256. Corpus validation verifies the metric
contract's exact size, identity, formulas, thresholds, and reference vectors before
accepting the manifest. `build_commons_catalog.py` verifies all audited originals and
emits the derived catalog to stdout:

```bash
uv run python build_commons_catalog.py \
  --foreground-dir /absolute/external/audited-commons-a \
  --foreground-dir /absolute/external/audited-commons-b \
  --foreground-dir /absolute/external/audited-commons-c \
  > /tmp/commons-catalog.json
```

Review the diff, replace the checked-in catalog, and update the manifest's catalog
hash together. Never check in the original or derived media.

Production inference emits the strict prediction-index v2 contract documented in
`docs/model-qualification/golden-corpus.md`. Build and identify the exact Rust
runner before building a descriptor. `PRODUCER_REVISION` must be the real immutable
40- or 64-hex application-source revision; a branch name, placeholder, or the
reserved all-zero diagnostic identity is not release evidence. The runtime-source
values must describe the exact source/archive used by the static link, and the full
source revision must agree with the `git-commit-id` returned by the linked runtime.

```bash
export BG_DESTROYER_BUILD_REVISION="$PRODUCER_REVISION"
export BG_DESTROYER_ORT_SOURCE_KIND='<source-or-archive-kind>'
export BG_DESTROYER_ORT_SOURCE_LOCATOR='<immutable-source-or-archive-locator>'
export BG_DESTROYER_ORT_SOURCE_REVISION='<40-or-64-hex-ort-source-revision>'
export BG_DESTROYER_ORT_SOURCE_SHA256='<sha256-of-the-declared-source-or-archive>'
export BG_DESTROYER_ORT_BUILD_FLAGS='<complete-link-and-build-description>'
export BG_DESTROYER_ORT_LINKAGE='static'

cargo build --locked --release -p bg-qualification

/absolute/repository/target/release/bg-qualification describe-build \
  /absolute/external/bg-qualification-runner-build.json

uv run python build_qualification_run.py \
  --model-contract ../../models/qualification/u2netp.json \
  --model-artifact /absolute/models/u2netp.onnx \
  --runner-build-manifest /absolute/external/bg-qualification-runner-build.json \
  --runner-binary /absolute/repository/target/release/bg-qualification \
  --output-directory /absolute/external/u2netp-run

/absolute/repository/target/release/bg-qualification \
  /absolute/external/u2netp-run/run-descriptor.json \
  /absolute/repository/models/qualification/u2netp.json \
  /absolute/models/u2netp.onnx \
  /absolute/external/bg-destroyer-golden-v1 \
  /absolute/external/u2netp-predictions
```

`describe-build` queries the same linked ORT instance used for inference and writes
the exact executable hash/size, target triple, build profile, Rust compiler, ORT
version/build information, `ort` binding/API identity, explicitly selected CPU EP,
arena and graph-optimization settings, resolved intra-op thread count, linkage, and
embedded runtime source/build metadata. Generate it after any stripping or signing;
changing the executable afterward invalidates the manifest.

For a diagnostic-only local run, unset `BG_DESTROYER_BUILD_REVISION` and all
`BG_DESTROYER_ORT_*` variables, rebuild, run `describe-build`, and pass the resulting
manifest and binary to the builder. The builder derives the reserved forty-zero
producer revision from that manifest. The run report labels the producer and runtime
bindings separately. An all-zero producer, unrecorded runtime, or non-`release`
runner remains promotion-ineligible even if the export is complete and its numeric
and human-review gates pass.

The builder independently hashes the runner binary, validates the closed build
manifest and runtime identity, and copies that manifest into the descriptor bundle.
It also copies the exact root manifest plus every catalog, metric contract, and
exact-alpha attestation registry that those root bytes bind. It verifies each hash
and declared size before creating the output, preserves safe nested relative paths,
rejects case-folded collisions/traversal/symlinks, and writes every file atomically
without replacement. The run descriptor is written last, so its presence marks a
self-contained metadata bundle. The builder derives all oriented dimensions and
input identities from the normalized corpus.

The Rust CLI validates the build manifest against the invoking executable and linked
runtime, verifies the descriptor, model contract, ONNX bytes, manifest, and every
input, and runs the same `bg-inference` stages as the desktop at strength 50. It
continues after individual case failures and atomically emits raw final `uint8`
alpha planes plus prediction-index v2 (`prediction-index.json`) and run-report v2
(`run-report.json`). The prediction
directory retains `runner/bg-qualification-runner.bin` and
`runner/runner-build-manifest.json`; the evaluator re-hashes both and cross-checks
their contents against prediction provenance. Output directories must be new or
empty, and generated evidence stays outside the repository.

Run release qualification on an isolated host whose finalized runner, descriptor
bundle, model, and corpus cache are immutable throughout the run. Hash revalidation
detects ordinary changes but cannot close every same-user path-replacement race on a
shared mutable host.

```bash
uv run python evaluate_quality.py \
  --corpus-cache /absolute/external/bg-destroyer-golden-v1 \
  --baseline-index /absolute/predictions/u2netp/prediction-index.json \
  --candidate-index /absolute/predictions/candidate/prediction-index.json \
  --human-review /absolute/reviews/candidate-review.json \
  --report reports/candidate-quality.json
```

Only exact procedural or exact recomposited alpha can approve a candidate. Published
estimated mattes, binary masks, and qualitative evidence are reported but cannot
improve an automatic gate. Both baseline and candidate must use removal strength 50.
The JSON report records the exact metric-contract ID and SHA-256 used for the result.

Exact recomposited cases additionally require a per-case canonical record hash from
the manifest-pinned `quality/golden/v1/exact-alpha-attestations.json` registry. The
strict record contract is documented in `docs/model-qualification/golden-corpus.md`;
the checked-in registry is intentionally empty until independently exact sources,
approved licenses, and named human review are available.

Human review is an independent promotion gate, not a metric inferred by Python. The
attestation schema is `quality/golden/v1/human-review-attestation.schema.json` and
the review protocol is documented in `docs/model-qualification/golden-corpus.md`.
Each attestation pins one candidate's prediction index, model, corpus manifest, and
producer revision and covers every hair, fur, thin-structure, and empty-scene case.
Repeat `--human-review` when evaluating multiple candidates. With no attestation the
numeric report is still written, but promotion remains incomplete and the command
returns a nonzero status. Invalid bindings and placeholder review evidence fail
closed as report-contract errors.

## Container workflow

The Dockerfile pins the multi-architecture base image index to:

```text
python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5
```

Build and record the resulting local image identity:

```bash
docker build --pull=false --platform linux/amd64 --tag bg-destroyer-model-export:0.1 .
docker image inspect bg-destroyer-model-export:0.1 --format '{{.Id}}'
```

The report always records the pinned base digest and whether it ran inside a container. Record the final image ID alongside the two export reports; it cannot be pre-recorded until the locked image has actually been built.

Mount this directory at `/work` to retain sources, artifacts, and reports:

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  --volume "$PWD:/work" \
  bg-destroyer-model-export:0.1 \
  /opt/model-export/export_birefnet.py \
  --source-dir /work/sources \
  --output /work/artifacts/container-export.onnx \
  --report /work/reports/container-export.json
```

## Why the deform-convolution patch exists

BiRefNet-lite uses `torchvision::deform_conv2d`, which the legacy PyTorch exporter does not lower by itself. The environment pins `masamitsu-murase/deform_conv2d_onnx_exporter` to commit `ed84d9114b4ab17c5e0a5dc8a412c0d57743a402`. The in-memory fixed-shape dimension fallback mirrors BiRefNet's upstream export notebook; the installed dependency is not edited.

The export report is the authoritative machine-readable record of package versions, source identities, command, graph contract, checker result, runtime provider, parity measurements, artifact byte size, and artifact SHA-256.
