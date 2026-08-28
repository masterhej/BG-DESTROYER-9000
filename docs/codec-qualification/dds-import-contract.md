# DDS import qualification contract

Status: decoder-core foundation only. DDS is **not** a supported application
input, picker extension, IPC value, preview source, or production pipeline
format. This document does not widen the five-format schema-v2 release contract.

## Strict decoder boundary

`bg_inference::dds::decode_dds` accepts caller-owned bytes only and returns a
straight `RGBA8` image or a typed `DdsError`. It has no path, filesystem,
network, picker, or discovery API.

It accepts exactly one base-level 2D surface whose width and height are each in
`1..=65,535` and whose decoded pixel count is at most 150,000,000. The declared
payload must consume the complete input after its header; trailing bytes and
truncation are both rejected. Allocation happens only after header, shape, and
exact-payload validation, and the output allocation is fallible.

Accepted layouts are legacy FOURCC `DXT1`, `DXT3`, `DXT5`, `ATI1`/`BC4U`, and
`ATI2`/`BC5U`; 16-, 24-, or 32-bit packed RGB/RGBA with non-overlapping
contiguous masks; and the equivalent DX10 `BC1`–`BC5` UNORM, `R8G8B8A8`, or
`B8G8R8A8` UNORM declarations (including their numeric sRGB tags). DX10 accepts
only `TEXTURE2D` with array size one.

The core rejects absent required DDS header fields, zero/oversized dimensions,
depth above one, mip chains, cubemaps, volume textures, DX10 arrays, all other
DX10 resource dimensions, signed BC variants, palettes, luminance layouts,
unsupported FOURCC/DXGI layouts, invalid RGB masks, and an inexact payload. The
error type distinguishes malformed header, bounds, non-2D shape, unsupported
variant, masks, and payload length so a later UI adapter can report actionable
per-item failures without inspecting strings.

## Pixel meaning

BC1 follows its transparent-color mode. BC2 reads its four-bit explicit alpha;
BC3 reads interpolated alpha. Packed layouts preserve their declared straight
alpha, or emit opaque alpha when no alpha mask is declared. The core exposes BC4
as `(R,R,R,255)` and BC5 as `(R,G,0,255)`. Those two mappings retain the raw
channels for diagnostic use; they do not claim that normal-map or single-channel
textures are ordinary color photographs.

DX10 sRGB tags are accepted only as the same numeric byte layout at this stage.
There is no DDS ICC/CICP policy, scene/color conversion, metadata preservation,
or release color claim yet. Any production integration must settle that policy
and run through the shared oriented-decode pipeline exactly once.

## Required evidence before product integration

The in-code tests are synthetic unit regressions only. They cannot qualify DDS
input. A later promotion patch must add externally produced, content-addressed
fixtures and independent decode evidence for all accepted variants, including
non-multiple-of-four dimensions; BC1 transparent mode; BC2/BC3 soft alpha;
BC4/BC5 channel mappings; 16/24/32-bit masks and byte order; and DX10 resource
headers. It must also retain a malformed/rejection corpus for bad flags, masks,
truncated and trailing payloads, decompression limits, mips, cubes, arrays,
volumes, unknown FOURCC/DXGI values, and each signed/unsupported variant.

Only after those fixtures, independent result checks, production-entry malformed
input fuzzing, color/orientation decisions, and clean installed package smokes on
Linux x64, Windows x64, macOS arm64, and macOS x64 pass may a separate reviewed
change route DDS through shared discovery and `bg-pipeline`. That change must
keep DDS export out of scope unless it introduces a separate encode and
round-trip qualification contract.
