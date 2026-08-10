from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from export_tools.orientation import decode_oriented_image


HEIGHT = 1024
WIDTH = 1024
MEAN = np.asarray([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 1, 3)
STD = np.asarray([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 1, 3)
MAX_INPUT_BYTES = 1024 * 1024 * 1024


def normalize_rgb(rgb: np.ndarray) -> np.ndarray:
    if rgb.shape != (HEIGHT, WIDTH, 3):
        raise ValueError(f"expected a 1024x1024 RGB array, got {rgb.shape}")
    normalized = (rgb.astype(np.float32) / np.float32(255.0) - MEAN) / STD
    return np.ascontiguousarray(normalized.transpose(2, 0, 1)[None, ...])


def load_image_input(path: Path) -> tuple[np.ndarray, dict[str, Any]]:
    size_bytes = path.stat().st_size
    if size_bytes > MAX_INPUT_BYTES:
        raise ValueError(f"image input exceeds {MAX_INPUT_BYTES} bytes")
    oriented, orientation, encoded_dimensions, encoded_mode = decode_oriented_image(
        path.read_bytes()
    )
    encoded_size = list(encoded_dimensions)
    oriented_size = [oriented.width, oriented.height]
    rgb = oriented.convert("RGB")
    resized = rgb.resize((WIDTH, HEIGHT), resample=Image.Resampling.BILINEAR)
    array = np.asarray(resized, dtype=np.uint8)
    return normalize_rgb(array), {
        "kind": "image",
        "path": str(path),
        "encoded_size": encoded_size,
        "encoded_mode": encoded_mode,
        "exif_orientation": int(orientation),
        "oriented_size": oriented_size,
        "resize": "stretch-1024x1024-pillow-bilinear",
    }


def synthetic_input(kind: str) -> tuple[np.ndarray, dict[str, Any]]:
    if kind == "zeros":
        array = np.zeros((1, 3, HEIGHT, WIDTH), dtype=np.float32)
    elif kind == "ramp":
        x = np.linspace(-2.0, 2.0, WIDTH, dtype=np.float32)
        y = np.linspace(-1.5, 1.5, HEIGHT, dtype=np.float32)
        xx = np.broadcast_to(x[None, :], (HEIGHT, WIDTH))
        yy = np.broadcast_to(y[:, None], (HEIGHT, WIDTH))
        array = np.stack((xx, yy, (xx + yy) * np.float32(0.5)), axis=0)[None, ...]
    elif kind == "noise":
        generator = np.random.default_rng(9000)
        array = generator.uniform(-2.0, 2.0, (1, 3, HEIGHT, WIDTH)).astype(
            np.float32
        )
    else:
        raise ValueError(f"unknown synthetic input: {kind}")
    return np.ascontiguousarray(array), {
        "kind": "synthetic",
        "name": kind,
        "shape": list(array.shape),
        "seed": 9000 if kind == "noise" else None,
    }
