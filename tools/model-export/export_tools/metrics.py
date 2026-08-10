from __future__ import annotations

from typing import Any

import numpy as np


DEFAULT_THRESHOLDS = {
    "mean_absolute_error": 1e-4,
    "percentile_99_9_absolute_error": 1e-3,
    "max_absolute_error": 1e-2,
}


def tensor_summary(value: np.ndarray) -> dict[str, Any]:
    return {
        "shape": list(value.shape),
        "dtype": str(value.dtype),
        "finite": bool(np.isfinite(value).all()),
        "minimum": float(np.min(value)),
        "maximum": float(np.max(value)),
    }


def error_metrics(reference: np.ndarray, candidate: np.ndarray) -> dict[str, float]:
    if reference.shape != candidate.shape:
        raise ValueError(f"shape mismatch: {reference.shape} != {candidate.shape}")
    if not np.isfinite(reference).all() or not np.isfinite(candidate).all():
        raise ValueError("cannot compare tensors containing NaN or infinity")
    difference = np.abs(
        reference.astype(np.float64, copy=False)
        - candidate.astype(np.float64, copy=False)
    )
    return {
        "mean_absolute_error": float(np.mean(difference)),
        "percentile_99_9_absolute_error": float(np.percentile(difference, 99.9)),
        "max_absolute_error": float(np.max(difference)),
    }


def threshold_results(
    metrics: dict[str, float], thresholds: dict[str, float] | None = None
) -> dict[str, Any]:
    limits = thresholds or DEFAULT_THRESHOLDS
    checks = {
        name: {"actual": metrics[name], "maximum": maximum, "passed": metrics[name] <= maximum}
        for name, maximum in limits.items()
    }
    return {"passed": all(item["passed"] for item in checks.values()), "checks": checks}
