# BiRefNet-lite-matting export evidence

Status: deterministic Linux host export passed on 2026-08-08. This is not release approval. Container execution, the licensed golden set, full quality comparison, written checkpoint-redistribution review, and Windows/macOS runtime smokes remain open.

## Immutable inputs

- Model: `ZhengPeng7/BiRefNet_lite-matting`
- Hugging Face revision: `99c33412e3f58e1f33187abdc8c435c645243690`
- Checkpoint: `model.safetensors`, 88,965,896 bytes, SHA-256 `ce8bcfc045e336322c0424a5863dcfb7e9ce8fed0a5fd4d1b2b20adf12d97243`
- Custom model code: 92,134 bytes, SHA-256 `af8568b5be406bf4d2a68a7ed6d72e40f73b37a1fb6fc9ebd71b5b3cbcd069c9`
- Custom config code: 298 bytes, SHA-256 `e7b8c2a74f6cea6a59553d517f71d47f2c1d90e670a13416af17c25fe2f3dc52`
- Transformers config: 418 bytes, SHA-256 `2050e7f1d76417bb167d86a22a52737de2a6e114c0f26c8df85c188366819d72`
- Model card: 4,959 bytes, SHA-256 `1181998ea9751085382da6d2ceff79e9e94e5ff5c45b03c44886e8b229bcfee9`
- Upstream MIT text at BiRefNet revision `25cb9309bacf3dde954e4584594e16e142c51de5`: 1,066 bytes, SHA-256 `92a7089e0915fc32bc40067560b398f1e6a7a5958abd7d04eda393629a5acefb`

The downloader in `tools/model-export/fetch_sources.py` accepts only HTTPS, writes a sibling temporary file, fsyncs it, and installs it only after exact size and SHA-256 verification. Transformers and Hugging Face are forced offline during model load. The hash-verified local custom code is copied into an isolated temporary modules cache so a stale global custom-code cache cannot satisfy the load.

## Toolchain and execution host

- OS: Linux `7.1.6-zen1-1-zen`, x86-64, glibc 2.44
- Python: CPython 3.11.11
- PyTorch / torchvision: 2.5.1+cpu / 0.20.1+cpu
- ONNX / ONNX Runtime: 1.17.0 / 1.28.0
- Transformers / timm: 4.48.3 / 1.0.14
- NumPy: 1.26.4
- Exporter: legacy `torch.onnx.export`, opset 17, constant folding enabled
- Deform-convolution exporter: upstream 1.2.0 module at commit `ed84d9114b4ab17c5e0a5dc8a412c0d57743a402`, vendored with original and normalized hashes plus its MIT notice
- Pinned container base: `python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5`

`uv.lock` records hashes for the complete 35-package environment. Docker and Podman were not installed on this host, so a built image ID and clean-container execution are still required before the first `plan.md` item becomes complete.

## Export command and graph contract

From `tools/model-export`:

```bash
uv sync --frozen
uv run python fetch_sources.py --output-dir sources
uv run python export_birefnet.py \
  --source-dir sources \
  --output artifacts/export-1.onnx \
  --report reports/export-1.json
```

The wrapper selects `model(input_image)[-1]`, applies sigmoid in FP32, and exposes only `alpha`. The checked graph has:

- input `input_image`, FP32 `[1,3,1024,1024]`, NCHW
- output `alpha`, FP32 `[1,1,1024,1024]`, NCHW
- opset 17, IR version 8
- 17,490 nodes and 437 initializers
- no external tensor-data files
- an upstream Sigmoid dependency for the graph output
- a passing full ONNX checker result

Fixed-size tracing warnings from the upstream Swin implementation are expected: the product contract deliberately forbids dynamic shapes, so the 1024-specific shape branches are constants by design.

## Deterministic artifact identity

Three clean host invocations, including one after isolated-cache hardening, produced identical files:

- size: 223,748,620 bytes
- SHA-256: `9a76e3d01ae507a79e4f83a7f24a1e2760b1de1ed93fc86bca8d507c01e4419c`
- metadata-stripped canonical graph SHA-256: `35b494886d4890a45c2fbdbef16020f05074de9688470046ec5635327587444a`

The graph is larger than the 88.9 MB source checkpoint because deformable convolution is lowered into standard ONNX primitives. Release download size and memory remain quality-gate considerations.

## Numerical and production-runtime evidence

Python ONNX Runtime used `CPUExecutionProvider`, sequential execution, one intra-op thread, one inter-op thread, and full graph optimization. All FP32 alpha tensors were finite and inside `[0,1]`.

| Input | MAE | 99.9th percentile | Maximum | Gate |
| --- | ---: | ---: | ---: | --- |
| zero tensor | `4.327899e-6` | `1.761317e-5` | `1.886487e-5` | pass |
| deterministic ramp | `7.615931e-7` | `5.155802e-6` | `7.063150e-6` | pass |
| seeded noise | `5.947049e-7` | `4.127622e-6` | `1.403689e-5` | pass |

Limits are MAE `1e-4`, 99.9th-percentile absolute error `1e-3`, and maximum absolute error `1e-2` for every case. These diagnostics do not count as the required 60-image golden set.

The derived artifact also passed `current_ort_loads_and_runs_the_quality_candidate` through the production Rust `ort` 1.28 path on Linux x64. That test builds a portrait PNG, applies the candidate's ImageNet normalization and 1024 stretch, creates a session, runs inference, clamps the in-graph alpha, bilinearly restores the oriented source dimensions, and verifies a nontrivial same-size result. Windows x64, macOS arm64, and macOS x64 remain untested.

## Release disposition

The artifact identity is recorded only in `models/candidates.json`. It must not enter `models/manifest.json` until the remaining model gate passes. In particular, an MIT code license and an MIT model-card field do not by themselves establish that the exact checkpoint may be redistributed; written review is still required.

The production tensor/runtime contract is separately frozen in
`models/qualification/birefnet-lite-matting.json` (1,161 bytes, SHA-256
`d72f99fb12948cb59342b506b94c012cdeee13d48a76d6aefb45b23c5e4610a4`).
It is qualification-only, not a release-manifest entry. Rust rejects unknown
contract fields, verifies the ONNX byte identity before session creation, and checks
the graph's exact `input_image`/`alpha` float32 tensor names and fixed shapes against
that contract.
