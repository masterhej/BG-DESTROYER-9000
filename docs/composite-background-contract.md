# Saved background composite contract

The schema-v2 `operations.composite` stage is optional and runs in exactly this
order:

```text
oriented decode → optional removal → optional resize → optional composite → encode → atomic persist
```

It is an export operation, not a result-inspector display setting. When absent,
the existing alpha contract is unchanged. When present, it creates fully opaque
straight RGBA pixels before the format encoder runs. PNG, lossless WebP, BMP,
and TIFF therefore store opaque pixels; JPEG receives the already opaque result
and its required JPEG matte has no visible effect.

## Backdrop modes

- `solid` composites the foreground over an explicit RGB color.
- `blurredSource` takes the independently oriented original source, makes it
  opaque before processing, applies the selected radius from 1 through 64 in
  scene-linear RGB, and places it behind the post-removal/post-resize cutout.
- `image` decodes a user-selected absolute local image through the same
  EXIF-aware decoder. It is independently oriented, then centered and either
  `cover`-scaled with a center crop or `stretch`-scaled to the final foreground
  dimensions. If that background has alpha, it is flattened over black before
  the foreground is placed over it.

Foreground/background blending is performed in scene-linear RGB with the
foreground's straight alpha. The output alpha is then exactly 255. The stage
uses the shared full-image work gate and checks a 1.5 GB aggregate working
budget; custom image decoding also retains the decoder's normal source limits.

## Safety and preview semantics

Custom image paths must be absolute and contain no `..` component. The output
planner treats that selected image as a protected batch input: rename/skip and
replace-existing-output cannot overwrite it, even when it happens to match a
candidate output name. A failed custom image affects only that item; remaining
batch items continue.

The result inspector opens the persisted output and makes its bounded PNG
preview from those saved bytes. For unscaled previews, the test suite compares
every inspector preview pixel directly to the exported composite. Checker,
white, black, and custom inspector backgrounds remain display-only and never
change a saved file.

The desktop keeps a custom background path out of path-free preferences and
presets. It enters the current pipeline snapshot and, only after the user
explicitly enables local workflow history, the exact retained run used for
replay. It never enters telemetry or a remote service. See
`workflow-history-contract.md` for retention and deletion semantics.
