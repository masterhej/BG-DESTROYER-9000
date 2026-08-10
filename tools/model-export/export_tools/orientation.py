from __future__ import annotations

import io

from PIL import Image, ImageOps


def decode_oriented_image(
    encoded: bytes,
) -> tuple[Image.Image, int, tuple[int, int], str]:
    """Decode bytes and apply EXIF orientation exactly once.

    Pillow can choose a different TIFF decoder for filesystem paths and in-memory
    streams; the path-backed decoder mutates size/tag state for orientations 5–7.
    Always decoding the already identity-checked bytes through ``BytesIO`` freezes
    one tested behavior for corpus and exporter diagnostics.
    """

    with Image.open(io.BytesIO(encoded)) as source:
        orientation = int(source.getexif().get(274, 1))
        encoded_mode = source.mode
        tags = getattr(source, "tag_v2", None)
        encoded_width = int(tags.get(256, source.width)) if tags is not None else source.width
        encoded_height = (
            int(tags.get(257, source.height)) if tags is not None else source.height
        )
        oriented = ImageOps.exif_transpose(source)
        oriented.load()
        return (
            oriented.copy(),
            orientation,
            (encoded_width, encoded_height),
            encoded_mode,
        )
