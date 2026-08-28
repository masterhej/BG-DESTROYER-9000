# User preset contract

User presets are explicit, local `presets-v1.json` documents kept in the app
configuration directory. A document is schema version 1 and contains at most
50 presets. Every preset has its own version 1, a canonical lowercase UUID,
a non-control name of at most 48 characters, and a strict settings object.
Duplicate IDs and case-insensitive duplicate names fail closed.

Each settings bundle includes the current removal engine/strength, filename
template and collision policy, resize settings, output codec settings, JPEG
matte, and safe saved-background settings (`none`, `solid`, or
`blurredSource`). Loading a preset applies those values through the existing
schema-v2 `ImagePipeline` builder; it never creates a separate processing path.

Presets intentionally exclude all paths: output directories, queue items,
original/result images, and custom background image paths. Applying one also
clears any currently chosen custom background image. The ordinary preferences
file remains a separate, last-used-defaults document; it does not become a
surprise preset store.

The desktop additionally supplies three generic exact-dimension shortcuts:
Square 1080, Landscape 1920×1080, and Portrait 1080×1350. They enable resize,
set the requested dimensions, and select explicit center-crop `fill`. They are
not social-network presets or a claim that those dimensions are timeless.

Preset publication is atomic: a sibling temporary file is flushed and synced
before replacement. The app performs no network request, telemetry, or file
scanning when presets are loaded, saved, updated, or deleted.
