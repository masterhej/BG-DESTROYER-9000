# AVIF independent encoder-to-decoder cross-binding probe

This is a qualification-only diagnostic package. It is intentionally excluded
from the production Cargo workspace and has no schema, picker, IPC, UI, file-I/O,
atomic-persistence, packaging, or release integration.

**Status: narrow diagnostic evidence, not a qualified codec.** The probe closes
one specific gap: bytes returned by the direct-libavif/libaom package's public
Rust encoder API are passed to the separately linked `libgav1` independent decoder
through the project-owned narrow extractor and public-C-API wrapper:

```text
frozen procedural dirty-alpha RGBA8
  -> avif-libavif-aom::encode_rgba8
  -> owned candidate AVIF container bytes
  -> avif-libgav1 extractor + libgav1 native wrapper
  -> bounded straight RGBA8 plus container/sample/plane cross-binding facts
```

The encoder and independent decoder are structurally disjoint. This is not a
descriptor-bound v2 receipt, corpus run, or promotion artifact.

## Frozen diagnostic

`run_all_qualities()` uses the same deterministic 37×29 procedural raster as
`tools/codec-qualification/generate_avif_raster_fixture.py`. It contains opaque,
soft-alpha, and fully transparent pixels, and every transparent pixel has nonzero
hidden RGB. Exactly one encode and one decoded plane are live at a time while the
probe runs color qualities 1 through 100 sequentially.

The independent stage records container, primary/alpha sample, visible Y/U/V/alpha
plane, and final RGBA/alpha hashes for every quality. Alpha must remain exact at
every quality. Quality 100 remains explicitly lossy under matrix 6; the diagnostic
caps maximum RGB channel delta at 3 and aggregate absolute RGB error at 3,072 to
account for the reviewed one-channel conversion delta between candidate libavif
and the independent fixed-point BT.601 converter.

## Exact build identity

An ordinary Cargo invocation fails closed. The package accepts only native Linux x64
and requires these sentinels to equal `qualification-only`:

- `BG_DESTROYER_AVIF_INDEPENDENT_CROSS_BINDING`
- `BG_DESTROYER_AVIF_AOM_NATIVE`
- `BG_DESTROYER_AVIF_LIBGAV1_NATIVE` when building the `native-diagnostic` feature

The encoder and `libgav1` dependencies independently re-open, hash, snapshot,
compile, and link their native inputs under their documented contracts. See the
dependency READMEs for the complete archive/header/tool identities.

## Limits and remaining gates

This probe must remain outside production. It does not satisfy the external fixture
manifest, named-human license approval, malformed-input fuzzing/sanitizers,
notices/SBOM/patent review, or installed Linux/Windows/macOS package gates.
