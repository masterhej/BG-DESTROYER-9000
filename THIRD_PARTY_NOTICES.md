# Third-party notices

This file highlights the primary runtime and model components. Release engineering must generate a complete dependency license inventory and SBOM from the lockfiles before a stable release.

## U²-Net Portable model

- Project: U²-Net, by Xuebin Qin and contributors
- Source: <https://github.com/xuebinqin/U-2-Net>
- Artifact mirror: <https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx>
- License: Apache License 2.0
- Model artifact SHA-256: `309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8`

The artifact is distributed separately and acquired by the application on first use.

## ONNX Runtime

- Project: Microsoft ONNX Runtime
- Source: <https://github.com/microsoft/onnxruntime>
- License: MIT
- Runtime version consumed by `ort` 2.0.0-rc.13: ONNX Runtime 1.28.0

## Tauri

- Project: Tauri
- Source: <https://github.com/tauri-apps/tauri>
- License: MIT OR Apache-2.0

## Rust `ort` bindings

- Project: ort
- Source: <https://github.com/pykeio/ort>
- License: MIT OR Apache-2.0

## Deform Conv2D ONNX exporter (development tooling only)

- Project: `deform_conv2d_onnx_exporter`, by Masamitsu MURASE
- Source revision: <https://github.com/masamitsu-murase/deform_conv2d_onnx_exporter/tree/ed84d9114b4ab17c5e0a5dc8a412c0d57743a402>
- License: MIT
- Use: vendored only under `tools/model-export/vendor`; it is not linked into or shipped with the application
