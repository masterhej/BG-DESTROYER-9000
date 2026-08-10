import unittest

import numpy as np

from export_tools.metrics import error_metrics, tensor_summary, threshold_results


class MetricsTests(unittest.TestCase):
    def test_identical_tensors_pass(self) -> None:
        value = np.asarray([[[[0.0, 0.5, 1.0]]]], dtype=np.float32)
        metrics = error_metrics(value, value.copy())
        self.assertEqual(metrics["mean_absolute_error"], 0.0)
        self.assertTrue(threshold_results(metrics)["passed"])
        self.assertTrue(tensor_summary(value)["finite"])

    def test_large_error_fails(self) -> None:
        reference = np.zeros((1, 1, 2, 2), dtype=np.float32)
        candidate = np.full((1, 1, 2, 2), 0.1, dtype=np.float32)
        self.assertFalse(threshold_results(error_metrics(reference, candidate))["passed"])

    def test_shape_mismatch_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "shape mismatch"):
            error_metrics(np.zeros((1,), dtype=np.float32), np.zeros((2,), dtype=np.float32))

    def test_non_finite_input_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "NaN or infinity"):
            error_metrics(
                np.asarray([np.nan], dtype=np.float32),
                np.asarray([0.0], dtype=np.float32),
            )


if __name__ == "__main__":
    unittest.main()
