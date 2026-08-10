from __future__ import annotations

import binascii
import hashlib
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


GENERATOR_ID = "bgd-procedural-v1"


class GenerationError(RuntimeError):
    """Raised when a generated corpus recipe is invalid."""


@dataclass(frozen=True)
class GeneratedArtifact:
    data: bytes
    media_type: str
    encoded_format: str
    mode: str
    width: int
    height: int
    exif_orientation: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def size_bytes(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class GeneratedPair:
    input: GeneratedArtifact
    alpha: GeneratedArtifact


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    checksum = binascii.crc32(kind)
    checksum = binascii.crc32(payload, checksum) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", checksum)


def _stored_zlib(payload: bytes) -> bytes:
    """Return a deterministic zlib stream made only of DEFLATE stored blocks."""

    output = bytearray(b"\x78\x01")
    position = 0
    while position < len(payload):
        block = payload[position : position + 65_535]
        position += len(block)
        output.append(1 if position == len(payload) else 0)
        output.extend(struct.pack("<H", len(block)))
        output.extend(struct.pack("<H", 0xFFFF ^ len(block)))
        output.extend(block)
    if not payload:
        output.extend(b"\x01\x00\x00\xff\xff")

    # Adler-32 is simple enough to define here, avoiding encoder-version drift.
    first = 1
    second = 0
    for start in range(0, len(payload), 5_552):
        for value in payload[start : start + 5_552]:
            first += value
            second += first
        first %= 65_521
        second %= 65_521
    output.extend(struct.pack(">I", (second << 16) | first))
    return bytes(output)


def canonical_png(pixels: np.ndarray, mode: str) -> bytes:
    """Encode 8-bit pixels with filter-none and deterministic stored DEFLATE."""

    expected_channels = {"L": 1, "RGB": 3, "RGBA": 4}
    if mode not in expected_channels:
        raise GenerationError(f"unsupported PNG mode: {mode}")
    if pixels.dtype != np.uint8:
        raise GenerationError("canonical PNG pixels must be uint8")

    if mode == "L":
        if pixels.ndim != 2:
            raise GenerationError("L pixels must have shape [height,width]")
        rows = pixels
    else:
        channels = expected_channels[mode]
        if pixels.ndim != 3 or pixels.shape[2] != channels:
            raise GenerationError(f"{mode} pixels must have {channels} channels")
        rows = pixels.reshape(pixels.shape[0], -1)

    height, width = pixels.shape[:2]
    if width <= 0 or height <= 0:
        raise GenerationError("PNG dimensions must be positive")
    if width > 65_535 or height > 65_535:
        raise GenerationError("generated fixture dimensions exceed the corpus limit")

    scanlines = bytearray()
    for row in rows:
        scanlines.append(0)
        scanlines.extend(row.tobytes(order="C"))

    color_type = {"L": 0, "RGB": 2, "RGBA": 6}[mode]
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", _stored_zlib(bytes(scanlines)))
        + _png_chunk(b"IEND", b"")
    )


def canonical_tiff(pixels: np.ndarray, orientation: int) -> bytes:
    """Encode an uncompressed little-endian RGB/RGBA TIFF with orientation."""

    if pixels.dtype != np.uint8 or pixels.ndim != 3 or pixels.shape[2] not in {3, 4}:
        raise GenerationError("TIFF pixels must be uint8 RGB or RGBA")
    if orientation not in range(1, 9):
        raise GenerationError("TIFF orientation must be in 1..8")

    height, width, channels = pixels.shape
    entries: list[tuple[int, int, int, int]] = []
    entry_count = 11
    ifd_size = 2 + entry_count * 12 + 4
    bits_offset = 8 + ifd_size
    pixel_offset = bits_offset + channels * 2

    entries.extend(
        [
            (256, 4, 1, width),
            (257, 4, 1, height),
            (258, 3, channels, bits_offset),
            (259, 3, 1, 1),
            (262, 3, 1, 2),
            (273, 4, 1, pixel_offset),
            (274, 3, 1, orientation),
            (277, 3, 1, channels),
            (278, 4, 1, height),
            (279, 4, 1, int(pixels.size)),
            (284, 3, 1, 1),
        ]
    )
    if channels == 4:
        # Retain PlanarConfiguration and add unassociated alpha semantics.
        entries.append((338, 3, 1, 2))
        entry_count = 12
        ifd_size = 2 + entry_count * 12 + 4
        bits_offset = 8 + ifd_size
        pixel_offset = bits_offset + channels * 2
        entries = [
            (tag, kind, count, bits_offset if tag == 258 else pixel_offset if tag == 273 else value)
            for tag, kind, count, value in entries
        ]

    output = bytearray(b"II\x2a\x00\x08\x00\x00\x00")
    output.extend(struct.pack("<H", len(entries)))
    for tag, kind, count, value in sorted(entries):
        output.extend(struct.pack("<HHI", tag, kind, count))
        if kind == 3 and count == 1:
            output.extend(struct.pack("<H", value))
            output.extend(b"\x00\x00")
        else:
            output.extend(struct.pack("<I", value))
    output.extend(struct.pack("<I", 0))
    output.extend(struct.pack("<" + "H" * channels, *([8] * channels)))
    output.extend(pixels.tobytes(order="C"))
    return bytes(output)


def _round_u8(values: np.ndarray) -> np.ndarray:
    return np.floor(np.clip(values, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _coordinates(width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    x = (np.arange(width, dtype=np.float64) + 0.5) / width
    y = (np.arange(height, dtype=np.float64) + 0.5) / height
    return np.meshgrid(x, y)


def _soft_circle(
    x: np.ndarray,
    y: np.ndarray,
    center_x: float,
    center_y: float,
    radius: float,
    softness: float,
) -> np.ndarray:
    distance = np.sqrt((x - center_x) ** 2 + (y - center_y) ** 2)
    return np.clip((radius + softness - distance) / max(softness, 1e-12), 0.0, 1.0)


def _soft_box(
    x: np.ndarray,
    y: np.ndarray,
    left: float,
    top: float,
    right: float,
    bottom: float,
    softness: float,
) -> np.ndarray:
    inside = np.minimum.reduce((x - left, right - x, y - top, bottom - y))
    return np.clip((inside + softness) / max(softness, 1e-12), 0.0, 1.0)


def _line(
    x: np.ndarray,
    y: np.ndarray,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    width: float,
) -> np.ndarray:
    dx = x1 - x0
    dy = y1 - y0
    denominator = max(dx * dx + dy * dy, 1e-12)
    projection = np.clip(((x - x0) * dx + (y - y0) * dy) / denominator, 0.0, 1.0)
    distance = np.sqrt((x - (x0 + projection * dx)) ** 2 + (y - (y0 + projection * dy)) ** 2)
    feather = min(0.004, width * 0.45)
    return np.clip((width * 0.5 + feather - distance) / max(feather, 1e-12), 0.0, 1.0)


def _recipe_alpha(recipe: str, width: int, height: int, seed: int) -> np.ndarray:
    x, y = _coordinates(width, height)
    if recipe.startswith("orientation-asymmetric"):
        body = _soft_box(x, y, 0.10, 0.18, 0.68, 0.78, 0.008)
        head = _soft_circle(x, y, 0.68, 0.30, 0.15, 0.008)
        diagonal = _line(x, y, 0.18, 0.70, 0.86, 0.88, 0.025)
        hole = _soft_circle(x, y, 0.31, 0.43, 0.085, 0.006)
        return np.maximum.reduce((body * (1.0 - hole), head, diagonal))
    if recipe.startswith("empty-"):
        return np.zeros((height, width), dtype=np.float64)
    if recipe == "graphics-thin-rules":
        alpha = np.zeros((height, width), dtype=np.float64)
        for index in range(11):
            offset = 0.08 + index * 0.078
            alpha = np.maximum(alpha, _line(x, y, offset, 0.12, 0.92 - offset * 0.18, 0.88, 0.006 + (index % 3) * 0.002))
        return alpha
    if recipe == "graphics-counter-glyphs":
        outer_a = _soft_circle(x, y, 0.30, 0.48, 0.22, 0.008)
        inner_a = _soft_circle(x, y, 0.30, 0.48, 0.105, 0.006)
        outer_b = _soft_box(x, y, 0.53, 0.22, 0.83, 0.76, 0.008)
        hole_b1 = _soft_circle(x, y, 0.66, 0.38, 0.085, 0.006)
        hole_b2 = _soft_circle(x, y, 0.66, 0.61, 0.085, 0.006)
        return np.maximum(outer_a * (1.0 - inner_a), outer_b * (1.0 - np.maximum(hole_b1, hole_b2)))
    if recipe == "graphics-diagonal-lines":
        alpha = np.zeros((height, width), dtype=np.float64)
        for index in range(15):
            start = -0.25 + index * 0.095
            alpha = np.maximum(alpha, _line(x, y, start, 0.04, start + 0.48, 0.96, 0.007))
        return alpha
    if recipe == "graphics-holes":
        outer = _soft_box(x, y, 0.07, 0.12, 0.93, 0.88, 0.006)
        holes = np.zeros_like(outer)
        for row in range(3):
            for column in range(6):
                holes = np.maximum(holes, _soft_circle(x, y, 0.16 + column * 0.135, 0.28 + row * 0.22, 0.047, 0.005))
        return outer * (1.0 - holes)
    if recipe == "soft-alpha-shadow":
        object_alpha = _soft_circle(x, y, 0.46, 0.43, 0.23, 0.018)
        shadow = 0.48 * np.exp(-(((x - 0.58) / 0.27) ** 2 + ((y - 0.70) / 0.09) ** 2) * 2.0)
        return np.maximum(object_alpha, shadow)
    if recipe == "soft-alpha-veil":
        coordinate = (x - 0.18) * 0.72 + (y - 0.04) * 0.46
        band = np.clip(1.0 - np.abs(coordinate - 0.44) / 0.34, 0.0, 1.0)
        ripples = 0.72 + 0.20 * np.sin((x * 13.0 + y * 7.0) * math.pi)
        return np.clip(band * ripples, 0.0, 0.72)
    if recipe == "multi-object":
        circle = _soft_circle(x, y, 0.24, 0.30, 0.17, 0.008)
        box = _soft_box(x, y, 0.44, 0.52, 0.76, 0.83, 0.008)
        spokes = np.zeros_like(circle)
        for index in range(12):
            angle = index * math.tau / 12.0
            spokes = np.maximum(spokes, _line(x, y, 0.78, 0.26, 0.78 + 0.17 * math.cos(angle), 0.26 + 0.17 * math.sin(angle), 0.009))
        return np.maximum.reduce((circle, box, spokes))
    if recipe == "frame-touch":
        left = _soft_circle(x, y, -0.02, 0.34, 0.29, 0.008)
        bottom = _soft_box(x, y, 0.47, 0.60, 1.02, 1.03, 0.008)
        filament = _line(x, y, 0.05, 0.96, 0.93, 0.05, 0.008)
        return np.maximum.reduce((left, bottom, filament))
    raise GenerationError(f"unknown generated recipe: {recipe}")


def _background(recipe: str, width: int, height: int, seed: int) -> np.ndarray:
    x, y = _coordinates(width, height)
    if recipe == "empty-solid":
        return np.broadcast_to(np.array([0.31, 0.48, 0.67]), (height, width, 3)).copy()
    if recipe == "empty-gradient":
        return np.stack((0.15 + 0.65 * x, 0.20 + 0.55 * y, 0.74 - 0.42 * x), axis=2)
    if recipe in {"empty-noise", "empty-rgba"}:
        generator = np.random.default_rng(seed)
        noise = generator.random((height, width, 3), dtype=np.float64)
        return 0.12 + noise * 0.76
    wave = 0.5 + 0.5 * np.sin((x * 4.0 + y * 2.7 + seed * 0.01) * math.pi)
    return np.stack((0.08 + 0.32 * y, 0.13 + 0.30 * wave, 0.20 + 0.42 * x), axis=2)


def _foreground(width: int, height: int, seed: int) -> np.ndarray:
    x, y = _coordinates(width, height)
    stripe = 0.5 + 0.5 * np.sin((x * 17.0 - y * 11.0 + seed * 0.03) * math.pi)
    return np.stack((0.88 - 0.18 * y, 0.26 + 0.36 * stripe, 0.13 + 0.48 * x), axis=2)


def _apply_orientation(pixels: np.ndarray, orientation: int) -> np.ndarray:
    if orientation == 1:
        return pixels
    if orientation == 2:
        return np.fliplr(pixels)
    if orientation == 3:
        return np.flipud(np.fliplr(pixels))
    if orientation == 4:
        return np.flipud(pixels)
    if orientation == 5:
        return np.swapaxes(pixels, 0, 1)
    if orientation == 6:
        return np.rot90(pixels, k=3)
    if orientation == 7:
        return np.flip(np.swapaxes(pixels, 0, 1), axis=(0, 1))
    if orientation == 8:
        return np.rot90(pixels, k=1)
    raise GenerationError("orientation must be in 1..8")


def generate_pair(parameters: dict[str, Any]) -> GeneratedPair:
    recipe = parameters.get("recipe")
    width = parameters.get("width")
    height = parameters.get("height")
    seed = parameters.get("seed", 0)
    orientation = parameters.get("orientation", 1)
    input_mode = parameters.get("input_mode", "RGB")

    if not isinstance(recipe, str):
        raise GenerationError("generated recipe must be a string")
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        raise GenerationError("generated width and height must be positive integers")
    if not isinstance(seed, int) or not 0 <= seed <= 2**32 - 1:
        raise GenerationError("generated seed must be a uint32")
    if not isinstance(orientation, int) or orientation not in range(1, 9):
        raise GenerationError("generated orientation must be in 1..8")
    if input_mode not in {"RGB", "RGBA"}:
        raise GenerationError("generated input mode must be RGB or RGBA")

    alpha = _recipe_alpha(recipe, width, height, seed)
    background = _background(recipe, width, height, seed)
    foreground = _foreground(width, height, seed)
    composite = foreground * alpha[:, :, None] + background * (1.0 - alpha[:, :, None])
    rgb = _round_u8(composite)

    if input_mode == "RGBA":
        x, y = _coordinates(width, height)
        source_alpha = np.maximum(alpha, 0.20 + 0.65 * (0.35 * x + 0.65 * y))
        if recipe == "empty-rgba":
            source_alpha = 0.08 + 0.84 * (0.5 + 0.5 * np.sin((x * 5.0 + y * 3.0) * math.pi))
        encoded_pixels = np.dstack((rgb, _round_u8(source_alpha)))
    else:
        encoded_pixels = rgb

    if recipe.startswith("orientation-asymmetric"):
        input_bytes = canonical_tiff(encoded_pixels, orientation)
        input_format = "tiff"
        input_media_type = "image/tiff"
    else:
        if orientation != 1:
            raise GenerationError("only orientation fixtures may use a non-default orientation")
        input_bytes = canonical_png(encoded_pixels, input_mode)
        input_format = "png"
        input_media_type = "image/png"

    oriented_alpha = _apply_orientation(_round_u8(alpha), orientation)
    alpha_bytes = canonical_png(oriented_alpha, "L")
    oriented_height, oriented_width = oriented_alpha.shape
    return GeneratedPair(
        input=GeneratedArtifact(
            data=input_bytes,
            media_type=input_media_type,
            encoded_format=input_format,
            mode=input_mode,
            width=width,
            height=height,
            exif_orientation=orientation,
        ),
        alpha=GeneratedArtifact(
            data=alpha_bytes,
            media_type="image/png",
            encoded_format="png",
            mode="L",
            width=oriented_width,
            height=oriented_height,
            exif_orientation=1,
        ),
    )


def write_pair(pair: GeneratedPair, input_path: Path, alpha_path: Path) -> None:
    input_path.parent.mkdir(parents=True, exist_ok=True)
    alpha_path.parent.mkdir(parents=True, exist_ok=True)
    input_path.write_bytes(pair.input.data)
    alpha_path.write_bytes(pair.alpha.data)
