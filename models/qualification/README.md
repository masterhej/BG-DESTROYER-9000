# Qualification-only runtime contracts

These JSON files are strict, content-addressable production-runtime contracts for
candidate evaluation. They are deliberately outside `models/manifest.json` and do
not make a candidate downloadable or release-runnable.

A qualification run records the exact JSON file SHA-256 as
`provenance.model.manifest_sha256`, verifies the separately supplied ONNX bytes
against the contract, and runs them through `bg-inference`. Promotion still requires
every gate in `AGENTS.md` and `plan.md`; copying one of these entries into the release
manifest is not approval.

Current contract identities:

- `u2netp.json`: 994 bytes, SHA-256
  `7725ec1f9e78d762e087baa2b4b4e78e8efba9440d79254f295a8362dddf6087`
- `birefnet-lite-matting.json`: 1,161 bytes, SHA-256
  `d72f99fb12948cb59342b506b94c012cdeee13d48a76d6aefb45b23c5e4610a4`
