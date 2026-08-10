import tempfile
import unittest
from pathlib import Path

import onnx
from onnx import TensorProto, helper

from export_tools.onnx_validation import (
    canonical_graph_sha256,
    canonicalize_model,
    validate_model,
)


def write_valid_fixture(path: Path) -> None:
    graph = helper.make_graph(
        [helper.make_node("Sigmoid", ["input_image"], ["alpha"])],
        "fixture",
        [
            helper.make_tensor_value_info(
                "input_image", TensorProto.FLOAT, [1, 3, 1024, 1024]
            )
        ],
        [
            helper.make_tensor_value_info(
                "alpha", TensorProto.FLOAT, [1, 1, 1024, 1024]
            )
        ],
    )
    # The checker requires node output shape consistency, so bridge 3 channels to 1.
    graph.node.clear()
    graph.node.extend(
        [
            helper.make_node(
                "ReduceMean", ["input_image"], ["logits"], axes=[1], keepdims=1
            ),
            helper.make_node("Sigmoid", ["logits"], ["alpha"]),
        ]
    )
    model = helper.make_model(
        graph, opset_imports=[helper.make_opsetid("", 17)], producer_name="fixture"
    )
    onnx.save_model(model, path)


class OnnxValidationTests(unittest.TestCase):
    def test_accepts_contract_and_embedded_sigmoid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.onnx"
            write_valid_fixture(path)
            canonicalize_model(path, {"z": "last", "a": "first"})
            result = validate_model(path)
            self.assertTrue(result["sigmoid_in_graph"])
            self.assertEqual(result["opset"], 17)
            self.assertEqual(canonical_graph_sha256(path), canonical_graph_sha256(path))

    def test_rejects_wrong_output_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.onnx"
            write_valid_fixture(path)
            model = onnx.load_model(path)
            model.graph.output[0].name = "mask"
            model.graph.node[-1].output[0] = "mask"
            onnx.save_model(model, path)
            with self.assertRaisesRegex(Exception, "unexpected output contract"):
                validate_model(path)


if __name__ == "__main__":
    unittest.main()
