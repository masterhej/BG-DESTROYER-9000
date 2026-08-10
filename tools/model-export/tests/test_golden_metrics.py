import unittest

import numpy as np

from export_tools.golden_metrics import (
    alpha_quality_metrics,
    connectivity_error,
    empty_scene_false_positive,
    gradient_error,
    largest_four_connected_component,
    mse,
    opaque_recall,
    sad,
    validate_alpha,
)


class GoldenMetricValidationTests(unittest.TestCase):
    def test_alpha_requires_a_two_dimensional_floating_array(self) -> None:
        with self.assertRaisesRegex(TypeError, "NumPy array"):
            validate_alpha([[0.0]])  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "floating-point dtype"):
            validate_alpha(np.zeros((1, 1), dtype=np.uint8))
        with self.assertRaisesRegex(ValueError, "two-dimensional"):
            validate_alpha(np.zeros((1, 1, 1), dtype=np.float32))
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            validate_alpha(np.zeros((0, 1), dtype=np.float32))

    def test_alpha_rejects_nonfinite_and_out_of_range_values(self) -> None:
        for value in (np.nan, np.inf, -np.inf):
            with self.subTest(value=value), self.assertRaisesRegex(
                ValueError, "finite"
            ):
                validate_alpha(np.asarray([[value]], dtype=np.float64))
        for value in (-0.001, 1.001):
            with self.subTest(value=value), self.assertRaisesRegex(
                ValueError, r"\[0, 1\]"
            ):
                validate_alpha(np.asarray([[value]], dtype=np.float64))

    def test_pair_and_region_contracts_are_strict(self) -> None:
        matte = np.zeros((2, 2), dtype=np.float32)
        with self.assertRaisesRegex(ValueError, "alpha shape mismatch"):
            sad(matte, np.zeros((1, 2), dtype=np.float32))
        with self.assertRaisesRegex(TypeError, "boolean dtype"):
            sad(matte, matte, np.ones((2, 2), dtype=np.uint8))
        with self.assertRaisesRegex(ValueError, "region shape mismatch"):
            sad(matte, matte, np.ones((1, 2), dtype=np.bool_))
        with self.assertRaisesRegex(ValueError, "select at least one"):
            sad(matte, matte, np.zeros((2, 2), dtype=np.bool_))


class GoldenScalarMetricTests(unittest.TestCase):
    def test_identical_mattes_have_zero_error_and_perfect_guardrails(self) -> None:
        matte = np.asarray([[0.0, 0.25, 1.0]], dtype=np.float32)
        metrics = alpha_quality_metrics(matte, matte.copy())
        self.assertEqual(metrics["sad"], 0.0)
        self.assertEqual(metrics["mse"], 0.0)
        self.assertEqual(metrics["gradient"], 0.0)
        self.assertEqual(metrics["connectivity"], 0.0)
        self.assertEqual(metrics["opaque_recall"], 1.0)
        self.assertEqual(metrics["empty_scene_false_positive"], 0.0)

    def test_sad_and_mse_use_the_documented_units(self) -> None:
        truth = np.zeros((2, 2), dtype=np.float64)
        prediction = np.asarray([[0.0, 0.5], [1.0, 0.5]], dtype=np.float64)
        self.assertAlmostEqual(sad(truth, prediction), 2.0 / 1000.0)
        self.assertAlmostEqual(mse(truth, prediction), 0.375)

    def test_region_limits_scalar_metrics_and_guardrails(self) -> None:
        truth = np.asarray([[1.0, 1.0], [0.0, 0.0]], dtype=np.float32)
        prediction = np.asarray([[0.5, 0.0], [0.5, 1.0]], dtype=np.float32)
        region = np.asarray([[True, False], [True, False]], dtype=np.bool_)
        self.assertAlmostEqual(sad(truth, prediction, region), 1.0 / 1000.0)
        self.assertAlmostEqual(mse(truth, prediction, region), 0.25)
        self.assertEqual(opaque_recall(truth, prediction, region), 1.0)
        self.assertEqual(empty_scene_false_positive(truth, prediction, region), 1.0)

    def test_guardrails_are_thresholded_and_undefined_without_denominator(self) -> None:
        empty = np.zeros((1, 4), dtype=np.float64)
        prediction = np.asarray([[0.499, 0.5, 0.75, 0.0]], dtype=np.float64)
        self.assertIsNone(opaque_recall(empty, prediction))
        self.assertEqual(empty_scene_false_positive(empty, prediction), 0.5)

        opaque = np.ones((1, 4), dtype=np.float64)
        self.assertEqual(opaque_recall(opaque, prediction), 0.5)
        self.assertIsNone(empty_scene_false_positive(opaque, prediction))

    def test_guardrail_ground_truth_endpoint_tolerance_is_bounded(self) -> None:
        truth = np.asarray(
            [[1.0 - 0.5e-12, 1.0 - 2.0e-12, 0.5e-12, 2.0e-12]],
            dtype=np.float64,
        )
        prediction = np.asarray([[0.5, 0.0, 0.5, 0.0]], dtype=np.float64)
        self.assertEqual(opaque_recall(truth, prediction), 1.0)
        self.assertEqual(empty_scene_false_positive(truth, prediction), 1.0)


class ConnectivityMetricTests(unittest.TestCase):
    def test_largest_component_is_four_connected_with_row_major_ties(self) -> None:
        diagonal_tie = np.asarray(
            [[True, False], [False, True]],
            dtype=np.bool_,
        )
        expected = np.asarray(
            [[True, False], [False, False]],
            dtype=np.bool_,
        )
        np.testing.assert_array_equal(
            largest_four_connected_component(diagonal_tie), expected
        )

    def test_largest_component_handles_empty_and_connected_masks(self) -> None:
        empty = np.zeros((2, 3), dtype=np.bool_)
        np.testing.assert_array_equal(largest_four_connected_component(empty), empty)

        connected = np.asarray(
            [[True, True, False], [False, True, True]],
            dtype=np.bool_,
        )
        np.testing.assert_array_equal(
            largest_four_connected_component(connected), connected
        )

    def test_broken_bridge_has_positive_connectivity_error(self) -> None:
        truth = np.ones((1, 3), dtype=np.float64)
        prediction = np.asarray([[1.0, 0.0, 1.0]], dtype=np.float64)
        self.assertAlmostEqual(connectivity_error(truth, prediction), 1.0 / 1000.0)

    def test_zero_against_one_has_full_connectivity_error(self) -> None:
        truth = np.zeros((2, 2), dtype=np.float64)
        prediction = np.ones((2, 2), dtype=np.float64)
        self.assertAlmostEqual(connectivity_error(truth, prediction), 4.0 / 1000.0)

    def test_uniform_identical_endpoints_have_zero_connectivity_error(self) -> None:
        for value in (0.0, 1.0):
            with self.subTest(value=value):
                matte = np.full((3, 4), value, dtype=np.float32)
                self.assertEqual(connectivity_error(matte, matte.copy()), 0.0)

    def test_region_zeros_both_mattes_outside_selection(self) -> None:
        truth = np.zeros((2, 2), dtype=np.float64)
        prediction = np.asarray([[0.0, 1.0], [1.0, 1.0]], dtype=np.float64)
        region = np.asarray([[True, False], [False, False]], dtype=np.bool_)
        self.assertEqual(connectivity_error(truth, prediction, region), 0.0)

    def test_connectivity_rejects_nonfinite_alpha(self) -> None:
        truth = np.zeros((1, 1), dtype=np.float64)
        prediction = np.asarray([[np.nan]], dtype=np.float64)
        with self.assertRaisesRegex(ValueError, "finite"):
            connectivity_error(truth, prediction)


class GradientMetricTests(unittest.TestCase):
    def test_identical_and_uniform_endpoint_mattes_have_zero_edge_error(self) -> None:
        ramp = np.linspace(0.0, 1.0, 35, dtype=np.float64).reshape(5, 7)
        self.assertEqual(gradient_error(ramp, ramp.copy()), 0.0)
        for value in (0.0, 1.0):
            with self.subTest(value=value):
                matte = np.full((3, 4), value, dtype=np.float64)
                self.assertLess(gradient_error(matte, np.zeros_like(matte)), 1e-30)

    def test_shifted_edge_has_a_frozen_positive_error(self) -> None:
        truth = np.zeros((11, 13), dtype=np.float64)
        truth[:, 5:] = 1.0
        prediction = np.zeros_like(truth)
        prediction[:, 7:] = 1.0
        self.assertAlmostEqual(
            gradient_error(truth, prediction),
            0.18035499853019565,
            places=12,
        )

    def test_gradient_error_is_symmetric_under_transpose(self) -> None:
        truth = np.zeros((9, 13), dtype=np.float64)
        truth[2:8, 3:10] = 1.0
        prediction = np.zeros_like(truth)
        prediction[1:7, 4:11] = 1.0
        self.assertAlmostEqual(
            gradient_error(truth, prediction),
            gradient_error(truth.T.copy(), prediction.T.copy()),
            places=15,
        )

    def test_region_partitions_the_full_gradient_error_map(self) -> None:
        truth = np.zeros((8, 10), dtype=np.float64)
        truth[2:7, 2:8] = 1.0
        prediction = np.zeros_like(truth)
        prediction[1:6, 3:9] = 1.0
        left = np.zeros_like(truth, dtype=np.bool_)
        left[:, :5] = True
        right = ~left
        self.assertAlmostEqual(
            gradient_error(truth, prediction, left)
            + gradient_error(truth, prediction, right),
            gradient_error(truth, prediction),
            places=15,
        )

    def test_gradient_error_uses_strict_shared_validation(self) -> None:
        truth = np.zeros((2, 2), dtype=np.float64)
        with self.assertRaisesRegex(ValueError, "finite"):
            gradient_error(truth, np.full((2, 2), np.inf, dtype=np.float64))


if __name__ == "__main__":
    unittest.main()
