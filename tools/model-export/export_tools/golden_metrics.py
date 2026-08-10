"""Deterministic alpha-matte quality metrics for ``bgd-alpha-quality-v1``.

The public functions deliberately accept only non-empty, two-dimensional floating-point
alpha arrays whose values are finite and already in ``[0, 1]``. Benchmark code must not
silently normalize, clamp, flatten, or otherwise repair a model output before measuring
it. Optional regions are equally strict boolean arrays and must select at least one
pixel.
"""

from __future__ import annotations

import numpy as np


PROTOCOL_ID = "bgd-alpha-quality-v1"
FOREGROUND_THRESHOLD = 0.5
OPAQUE_TOLERANCE = 1e-12
CONNECTIVITY_LEVELS = tuple(level / 10.0 for level in range(11))
CONNECTIVITY_PHI_THRESHOLD = 0.15
GRADIENT_SIGMA = 1.4
GRADIENT_KERNEL_EPSILON = 1e-2
GRADIENT_NORMALIZATION = 1000.0


def validate_alpha(alpha: np.ndarray, *, name: str = "alpha") -> np.ndarray:
    """Validate and return an alpha matte without copying or coercing it."""

    if not isinstance(alpha, np.ndarray):
        raise TypeError(f"{name} must be a NumPy array")
    if not np.issubdtype(alpha.dtype, np.floating):
        raise TypeError(f"{name} must have a floating-point dtype, got {alpha.dtype}")
    if alpha.ndim != 2:
        raise ValueError(f"{name} must be two-dimensional, got shape {alpha.shape}")
    if alpha.size == 0:
        raise ValueError(f"{name} must not be empty")
    if not np.isfinite(alpha).all():
        raise ValueError(f"{name} must contain only finite values")

    minimum = float(np.min(alpha))
    maximum = float(np.max(alpha))
    if minimum < 0.0 or maximum > 1.0:
        raise ValueError(
            f"{name} values must be in [0, 1], got minimum {minimum} and "
            f"maximum {maximum}"
        )
    return alpha


def _validate_region(
    region: np.ndarray | None, shape: tuple[int, ...]
) -> np.ndarray | None:
    if region is None:
        return None
    if not isinstance(region, np.ndarray):
        raise TypeError("region must be a NumPy array")
    if region.dtype != np.bool_:
        raise TypeError(f"region must have boolean dtype, got {region.dtype}")
    if region.shape != shape:
        raise ValueError(f"region shape mismatch: {region.shape} != {shape}")
    if not np.any(region):
        raise ValueError("region must select at least one pixel")
    return region


def _validate_pair(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    ground_truth = validate_alpha(ground_truth, name="ground_truth")
    prediction = validate_alpha(prediction, name="prediction")
    if ground_truth.shape != prediction.shape:
        raise ValueError(
            f"alpha shape mismatch: {ground_truth.shape} != {prediction.shape}"
        )
    return ground_truth, prediction, _validate_region(region, ground_truth.shape)


def _selected(array: np.ndarray, region: np.ndarray | None) -> np.ndarray:
    return array if region is None else array[region]


def sad(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> float:
    """Return sum of absolute alpha differences divided by 1000."""

    ground_truth, prediction, region = _validate_pair(
        ground_truth, prediction, region
    )
    difference = np.abs(
        _selected(ground_truth, region).astype(np.float64, copy=False)
        - _selected(prediction, region).astype(np.float64, copy=False)
    )
    return float(np.sum(difference, dtype=np.float64) / 1000.0)


def mse(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> float:
    """Return mean squared alpha error over the full frame or selected region."""

    ground_truth, prediction, region = _validate_pair(
        ground_truth, prediction, region
    )
    difference = (
        _selected(ground_truth, region).astype(np.float64, copy=False)
        - _selected(prediction, region).astype(np.float64, copy=False)
    )
    return float(np.mean(np.square(difference), dtype=np.float64))


def _gradient_kernel_vectors() -> tuple[np.ndarray, np.ndarray, float]:
    """Build the separable first-order Gaussian derivative kernel."""

    half_size = int(
        np.ceil(
            GRADIENT_SIGMA
            * np.sqrt(
                -2.0
                * np.log(
                    np.sqrt(2.0 * np.pi)
                    * GRADIENT_SIGMA
                    * GRADIENT_KERNEL_EPSILON
                )
            )
        )
    )
    coordinates = np.arange(-half_size, half_size + 1, dtype=np.float64)
    gaussian = np.exp(
        -(coordinates**2) / (2.0 * GRADIENT_SIGMA**2)
    ) / (GRADIENT_SIGMA * np.sqrt(2.0 * np.pi))
    derivative = -coordinates * gaussian / GRADIENT_SIGMA**2

    # The established 2-D x filter is outer(gaussian, derivative), normalized
    # to unit L2 norm; the y filter is its transpose. Keep that normalization
    # while evaluating the mathematically equivalent separable correlations.
    norm = float(
        np.sqrt(
            np.sum(np.square(gaussian), dtype=np.float64)
            * np.sum(np.square(derivative), dtype=np.float64)
        )
    )
    if not np.isfinite(norm) or norm <= 0.0:
        raise RuntimeError("invalid Gaussian derivative kernel normalization")
    return gaussian, derivative, norm


_GRADIENT_GAUSSIAN, _GRADIENT_DERIVATIVE, _GRADIENT_KERNEL_NORM = (
    _gradient_kernel_vectors()
)


def _correlate_horizontal(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    radius = kernel.size // 2
    padded = np.pad(image, ((0, 0), (radius, radius)), mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(
        padded, kernel.size, axis=1
    )
    return np.einsum("ijk,k->ij", windows, kernel, optimize=False)


def _correlate_axis(
    image: np.ndarray, kernel: np.ndarray, *, axis: int
) -> np.ndarray:
    if axis == 1:
        return _correlate_horizontal(image, kernel)
    if axis == 0:
        return _correlate_horizontal(image.T, kernel).T
    raise ValueError(f"unsupported correlation axis {axis}")


def _gaussian_gradient_magnitude(alpha: np.ndarray) -> np.ndarray:
    horizontal_derivative = _correlate_axis(
        alpha, _GRADIENT_DERIVATIVE, axis=1
    )
    gradient_x = _correlate_axis(
        horizontal_derivative, _GRADIENT_GAUSSIAN, axis=0
    )
    horizontal_smoothed = _correlate_axis(
        alpha, _GRADIENT_GAUSSIAN, axis=1
    )
    gradient_y = _correlate_axis(
        horizontal_smoothed, _GRADIENT_DERIVATIVE, axis=0
    )
    gradient_x /= _GRADIENT_KERNEL_NORM
    gradient_y /= _GRADIENT_KERNEL_NORM
    return np.hypot(gradient_x, gradient_y)


def gradient_error(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> float:
    """Return first-order Gaussian-gradient magnitude error divided by 1000.

    ``bgd-alpha-quality-v1`` correlates each alpha matte with L2-normalized x
    and y first-order Gaussian derivative filters at sigma ``1.4``. Kernel
    support is truncated where the one-dimensional Gaussian falls below the
    conventional epsilon ``1e-2`` rule, producing a 9x9 filter. Image borders
    are extended with their nearest pixel. The metric is the sum of squared
    differences between the two gradient magnitudes, divided by ``1000``.
    A region selects error-map pixels after full-frame filtering so edges at a
    region boundary retain their real image context. Inputs are used as-is;
    there is no per-image min/max normalization.
    """

    ground_truth, prediction, region = _validate_pair(
        ground_truth, prediction, region
    )
    truth_gradient = _gaussian_gradient_magnitude(
        ground_truth.astype(np.float64, copy=False)
    )
    prediction_gradient = _gaussian_gradient_magnitude(
        prediction.astype(np.float64, copy=False)
    )
    difference = _selected(truth_gradient - prediction_gradient, region)
    squared_error = np.square(difference)
    return float(
        np.sum(squared_error, dtype=np.float64) / GRADIENT_NORMALIZATION
    )


def opaque_recall(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> float | None:
    """Return foreground-decision recall on ground-truth opaque pixels.

    Pixels with ground-truth alpha at least ``1 - 1e-12`` form the denominator, and a
    prediction of at least ``0.5`` is retained. ``None`` means the selected area
    contains no opaque ground-truth pixels, so recall is undefined rather than
    spuriously perfect.
    """

    ground_truth, prediction, region = _validate_pair(
        ground_truth, prediction, region
    )
    selected_truth = _selected(ground_truth, region)
    selected_prediction = _selected(prediction, region)
    opaque = selected_truth >= 1.0 - OPAQUE_TOLERANCE
    if not np.any(opaque):
        return None
    return float(np.mean(selected_prediction[opaque] >= FOREGROUND_THRESHOLD))


def empty_scene_false_positive(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> float | None:
    """Return the foreground-decision rate on ground-truth background pixels.

    Pixels with ground-truth alpha at most ``1e-12`` form the denominator. ``None``
    means there are no background pixels in the selected area.
    """

    ground_truth, prediction, region = _validate_pair(
        ground_truth, prediction, region
    )
    selected_truth = _selected(ground_truth, region)
    selected_prediction = _selected(prediction, region)
    background = selected_truth <= OPAQUE_TOLERANCE
    if not np.any(background):
        return None
    return float(np.mean(selected_prediction[background] >= FOREGROUND_THRESHOLD))


def largest_four_connected_component(mask: np.ndarray) -> np.ndarray:
    """Return the largest 4-connected true component in ``mask``.

    Equal-area components are resolved by the earliest true pixel in row-major order.
    A run-length union-find implementation avoids recursion and has memory proportional
    to the number of horizontal true runs rather than the full image's component labels.
    """

    if not isinstance(mask, np.ndarray):
        raise TypeError("mask must be a NumPy array")
    if mask.dtype != np.bool_:
        raise TypeError(f"mask must have boolean dtype, got {mask.dtype}")
    if mask.ndim != 2:
        raise ValueError(f"mask must be two-dimensional, got shape {mask.shape}")
    if mask.size == 0:
        raise ValueError("mask must not be empty")

    height, width = mask.shape
    run_rows: list[int] = []
    run_starts: list[int] = []
    run_ends: list[int] = []
    parents: list[int] = []
    areas: list[int] = []
    first_pixels: list[int] = []

    def find(run: int) -> int:
        root = run
        while parents[root] != root:
            root = parents[root]
        while parents[run] != run:
            parent = parents[run]
            parents[run] = root
            run = parent
        return root

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        if first_pixels[right_root] < first_pixels[left_root]:
            left_root, right_root = right_root, left_root
        parents[right_root] = left_root
        areas[left_root] += areas[right_root]
        first_pixels[left_root] = min(
            first_pixels[left_root], first_pixels[right_root]
        )

    previous_runs: list[tuple[int, int, int]] = []
    for row_index in range(height):
        row = mask[row_index]
        padded = np.empty(width + 2, dtype=np.bool_)
        padded[0] = False
        padded[-1] = False
        padded[1:-1] = row
        changes = np.diff(padded.astype(np.int8, copy=False))
        starts = np.flatnonzero(changes == 1)
        ends = np.flatnonzero(changes == -1)

        current_runs: list[tuple[int, int, int]] = []
        for start_value, end_value in zip(starts, ends, strict=True):
            start = int(start_value)
            end = int(end_value)
            run_index = len(parents)
            run_rows.append(row_index)
            run_starts.append(start)
            run_ends.append(end)
            parents.append(run_index)
            areas.append(end - start)
            first_pixels.append(row_index * width + start)
            current_runs.append((start, end, run_index))

        previous_index = 0
        current_index = 0
        while previous_index < len(previous_runs) and current_index < len(current_runs):
            previous_start, previous_end, previous_run = previous_runs[previous_index]
            current_start, current_end, current_run = current_runs[current_index]
            if previous_end <= current_start:
                previous_index += 1
                continue
            if current_end <= previous_start:
                current_index += 1
                continue

            union(previous_run, current_run)
            if previous_end < current_end:
                previous_index += 1
            elif current_end < previous_end:
                current_index += 1
            else:
                previous_index += 1
                current_index += 1

        previous_runs = current_runs

    result = np.zeros_like(mask)
    if not parents:
        return result

    roots = {find(run) for run in range(len(parents))}
    best_root = min(roots, key=lambda root: (-areas[root], first_pixels[root]))
    for run, (row, start, end) in enumerate(
        zip(run_rows, run_starts, run_ends, strict=True)
    ):
        if find(run) == best_root:
            result[row, start:end] = True
    return result


def connectivity_error(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> float:
    """Return the deterministic 4-connected alpha-matting connectivity error.

    The implementation follows the standard threshold-map formulation at levels 0.0
    through 1.0 in 0.1 increments, uses a 0.15 phi threshold, and divides the final sum
    by 1000. When a region is supplied, both mattes are set to zero outside it before
    constructing connectivity maps.
    """

    ground_truth, prediction, region = _validate_pair(
        ground_truth, prediction, region
    )
    truth = ground_truth.astype(np.float64, copy=False)
    candidate = prediction.astype(np.float64, copy=False)
    if region is not None:
        truth = np.where(region, truth, 0.0)
        candidate = np.where(region, candidate, 0.0)

    level_map = np.full(truth.shape, -1.0, dtype=np.float64)
    for level_index in range(1, len(CONNECTIVITY_LEVELS)):
        level = CONNECTIVITY_LEVELS[level_index]
        intersection = (truth >= level) & (candidate >= level)
        omega = largest_four_connected_component(intersection)
        newly_disconnected = (level_map < 0.0) & ~omega
        level_map[newly_disconnected] = CONNECTIVITY_LEVELS[level_index - 1]
    level_map[level_map < 0.0] = 1.0

    truth_delta = truth - level_map
    candidate_delta = candidate - level_map
    truth_phi = np.where(
        truth_delta >= CONNECTIVITY_PHI_THRESHOLD, 1.0 - truth_delta, 1.0
    )
    candidate_phi = np.where(
        candidate_delta >= CONNECTIVITY_PHI_THRESHOLD,
        1.0 - candidate_delta,
        1.0,
    )
    difference = np.abs(truth_phi - candidate_phi)
    return float(np.sum(difference, dtype=np.float64) / 1000.0)


def alpha_quality_metrics(
    ground_truth: np.ndarray,
    prediction: np.ndarray,
    region: np.ndarray | None = None,
) -> dict[str, float | None]:
    """Compute the complete ``bgd-alpha-quality-v1`` scalar metric set."""

    # Each metric validates independently so every public entry point retains the same
    # strict contract. This runner favors auditability over avoiding a few linear scans.
    return {
        "sad": sad(ground_truth, prediction, region),
        "mse": mse(ground_truth, prediction, region),
        "gradient": gradient_error(ground_truth, prediction, region),
        "connectivity": connectivity_error(ground_truth, prediction, region),
        "opaque_recall": opaque_recall(ground_truth, prediction, region),
        "empty_scene_false_positive": empty_scene_false_positive(
            ground_truth, prediction, region
        ),
    }
