from __future__ import annotations

import io
import math
from typing import Any

import numpy as np
from PIL import Image, UnidentifiedImageError

from export_tools.generator import (
    GeneratedArtifact,
    GeneratedPair,
    GenerationError,
    canonical_png,
)


COMPOSITOR_ID = "bgd-linear-composite-v1"


def _round_u8(values: np.ndarray) -> np.ndarray:
    return np.floor(np.clip(values, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _srgb_to_linear(values: np.ndarray) -> np.ndarray:
    return np.where(
        values <= 0.04045,
        values / 12.92,
        ((values + 0.055) / 1.055) ** 2.4,
    )


def _linear_to_srgb(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, 0.0, 1.0)
    return np.where(
        values <= 0.0031308,
        values * 12.92,
        1.055 * values ** (1.0 / 2.4) - 0.055,
    )


def _downsample_premultiplied(
    premultiplied: np.ndarray,
    alpha: np.ndarray,
    max_side: int,
) -> tuple[np.ndarray, np.ndarray]:
    height, width = alpha.shape
    factor = max(1, math.ceil(max(height, width) / max_side))
    if factor == 1:
        return premultiplied, alpha

    output_height = math.ceil(height / factor)
    output_width = math.ceil(width / factor)
    padded_height = output_height * factor
    padded_width = output_width * factor
    premultiplied_pad = np.zeros((padded_height, padded_width, 3), dtype=np.float64)
    alpha_pad = np.zeros((padded_height, padded_width), dtype=np.float64)
    valid = np.zeros((padded_height, padded_width), dtype=np.float64)
    premultiplied_pad[:height, :width] = premultiplied
    alpha_pad[:height, :width] = alpha
    valid[:height, :width] = 1.0

    block_shape = (output_height, factor, output_width, factor)
    counts = valid.reshape(block_shape).sum(axis=(1, 3))
    reduced_alpha = alpha_pad.reshape(block_shape).sum(axis=(1, 3)) / counts
    reduced_premultiplied = (
        premultiplied_pad.reshape(output_height, factor, output_width, factor, 3).sum(
            axis=(1, 3)
        )
        / counts[:, :, None]
    )
    return reduced_premultiplied, reduced_alpha


def _canvas_size(
    width: int,
    height: int,
    aspect: str,
    canvas_scale_percent: int,
) -> tuple[int, int]:
    scaled_width = math.ceil(width * canvas_scale_percent / 100)
    scaled_height = math.ceil(height * canvas_scale_percent / 100)
    if aspect == "square":
        side = max(scaled_width, scaled_height)
        return side, side
    if aspect == "portrait":
        # Canonical portrait frame is 3:4.
        unit = max(math.ceil(scaled_width / 3), math.ceil(scaled_height / 4))
        return 3 * unit, 4 * unit
    if aspect == "landscape":
        # Canonical landscape frame is 4:3.
        unit = max(math.ceil(scaled_width / 4), math.ceil(scaled_height / 3))
        return 4 * unit, 3 * unit
    raise GenerationError("composite aspect must be square, portrait, or landscape")


def _background(
    width: int,
    height: int,
    recipe: str,
    seed: int,
) -> np.ndarray:
    x = (np.arange(width, dtype=np.float64) + 0.5) / width
    y = (np.arange(height, dtype=np.float64) + 0.5) / height
    x, y = np.meshgrid(x, y)
    if recipe == "studio-cool":
        srgb = np.stack(
            (
                0.72 + 0.16 * y,
                0.78 + 0.12 * y,
                0.86 + 0.08 * x,
            ),
            axis=2,
        )
    elif recipe == "studio-warm":
        srgb = np.stack(
            (
                0.86 + 0.09 * y,
                0.70 + 0.15 * x,
                0.52 + 0.12 * (1.0 - y),
            ),
            axis=2,
        )
    elif recipe == "outdoor-soft":
        wave = 0.5 + 0.5 * np.sin((x * 2.3 + y * 1.7 + seed * 0.01) * math.pi)
        srgb = np.stack(
            (
                0.24 + 0.24 * wave,
                0.40 + 0.28 * y,
                0.32 + 0.30 * (1.0 - x),
            ),
            axis=2,
        )
    elif recipe == "textured-neutral":
        generator = np.random.default_rng(seed)
        noise = generator.random((height, width), dtype=np.float64) - 0.5
        base = 0.55 + 0.10 * x + 0.08 * y + 0.07 * noise
        srgb = np.stack((base * 1.02, base, base * 0.96), axis=2)
    else:
        raise GenerationError(f"unknown composite background recipe: {recipe}")
    return _srgb_to_linear(np.clip(srgb, 0.0, 1.0))


def compose_foreground(
    foreground_bytes: bytes,
    parameters: dict[str, Any],
) -> GeneratedPair:
    max_side = parameters.get("max_foreground_side", 1024)
    aspect = parameters.get("aspect")
    canvas_scale_percent = parameters.get("canvas_scale_percent", 125)
    align_x = parameters.get("align_x", 0.5)
    align_y = parameters.get("align_y", 0.5)
    background_recipe = parameters.get("background")
    seed = parameters.get("seed", 0)
    if not isinstance(max_side, int) or not 128 <= max_side <= 2048:
        raise GenerationError("max_foreground_side must be an integer in 128..2048")
    if not isinstance(canvas_scale_percent, int) or not 100 <= canvas_scale_percent <= 200:
        raise GenerationError("canvas_scale_percent must be an integer in 100..200")
    if not isinstance(align_x, (int, float)) or not 0.0 <= align_x <= 1.0:
        raise GenerationError("align_x must be in [0,1]")
    if not isinstance(align_y, (int, float)) or not 0.0 <= align_y <= 1.0:
        raise GenerationError("align_y must be in [0,1]")
    if not isinstance(background_recipe, str):
        raise GenerationError("composite background must be a recipe name")
    if not isinstance(seed, int) or not 0 <= seed <= 2**32 - 1:
        raise GenerationError("composite seed must be a uint32")

    try:
        with Image.open(io.BytesIO(foreground_bytes)) as image:
            image.load()
            if image.mode != "RGBA":
                raise GenerationError(
                    f"composite foreground must be straight RGBA, got {image.mode}"
                )
            rgba = np.asarray(image, dtype=np.uint8)
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise GenerationError(f"cannot decode composite foreground: {error}") from error

    alpha = rgba[:, :, 3].astype(np.float64) / 255.0
    foreground_linear = _srgb_to_linear(rgba[:, :, :3].astype(np.float64) / 255.0)
    premultiplied = foreground_linear * alpha[:, :, None]
    premultiplied, alpha = _downsample_premultiplied(
        premultiplied, alpha, max_side
    )
    foreground_height, foreground_width = alpha.shape
    canvas_width, canvas_height = _canvas_size(
        foreground_width,
        foreground_height,
        str(aspect),
        canvas_scale_percent,
    )
    offset_x = int(math.floor((canvas_width - foreground_width) * float(align_x) + 0.5))
    offset_y = int(math.floor((canvas_height - foreground_height) * float(align_y) + 0.5))

    canvas_alpha = np.zeros((canvas_height, canvas_width), dtype=np.float64)
    canvas_premultiplied = np.zeros((canvas_height, canvas_width, 3), dtype=np.float64)
    canvas_alpha[
        offset_y : offset_y + foreground_height,
        offset_x : offset_x + foreground_width,
    ] = alpha
    canvas_premultiplied[
        offset_y : offset_y + foreground_height,
        offset_x : offset_x + foreground_width,
    ] = premultiplied
    background = _background(canvas_width, canvas_height, background_recipe, seed)
    composite_linear = canvas_premultiplied + background * (1.0 - canvas_alpha[:, :, None])
    composite = _round_u8(_linear_to_srgb(composite_linear))
    target_alpha = _round_u8(canvas_alpha)
    input_bytes = canonical_png(composite, "RGB")
    alpha_bytes = canonical_png(target_alpha, "L")
    return GeneratedPair(
        input=GeneratedArtifact(
            data=input_bytes,
            media_type="image/png",
            encoded_format="png",
            mode="RGB",
            width=canvas_width,
            height=canvas_height,
            exif_orientation=1,
        ),
        alpha=GeneratedArtifact(
            data=alpha_bytes,
            media_type="image/png",
            encoded_format="png",
            mode="L",
            width=canvas_width,
            height=canvas_height,
            exif_orientation=1,
        ),
    )
