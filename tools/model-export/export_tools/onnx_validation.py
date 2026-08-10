from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any


EXPECTED_INPUT = {"name": "input_image", "shape": [1, 3, 1024, 1024]}
EXPECTED_OUTPUT = {"name": "alpha", "shape": [1, 1, 1024, 1024]}


class OnnxValidationError(RuntimeError):
    """Raised when an exported graph violates the runtime contract."""


def _shape(value_info: Any) -> list[int | None]:
    dimensions: list[int | None] = []
    for dimension in value_info.type.tensor_type.shape.dim:
        dimensions.append(dimension.dim_value if dimension.HasField("dim_value") else None)
    return dimensions


def _output_depends_on_sigmoid(model: Any, output_name: str) -> bool:
    producers = {
        output: node for node in model.graph.node for output in node.output if output
    }
    pending = [output_name]
    visited: set[str] = set()
    while pending:
        value = pending.pop()
        if value in visited:
            continue
        visited.add(value)
        node = producers.get(value)
        if node is None:
            continue
        if node.op_type == "Sigmoid":
            return True
        pending.extend(item for item in node.input if item)
    return False


def canonicalize_model(path: Path, metadata: dict[str, str]) -> None:
    import onnx

    model = onnx.load_model(path, load_external_data=False)
    del model.metadata_props[:]
    for key, value in sorted(metadata.items()):
        entry = model.metadata_props.add()
        entry.key = key
        entry.value = value
    model.graph.initializer.sort(key=lambda initializer: initializer.name)
    serialized = model.SerializeToString(deterministic=True)
    temporary = path.with_name(f".{path.name}.canonical.part")
    temporary.write_bytes(serialized)
    temporary.replace(path)


def canonical_graph_sha256(path: Path) -> str:
    import onnx

    model = onnx.load_model(path, load_external_data=False)
    model.producer_name = ""
    model.producer_version = ""
    model.doc_string = ""
    model.graph.doc_string = ""
    del model.metadata_props[:]
    model.graph.initializer.sort(key=lambda initializer: initializer.name)
    payload = model.SerializeToString(deterministic=True)
    return hashlib.sha256(payload).hexdigest()


def validate_model(path: Path) -> dict[str, Any]:
    import onnx
    from onnx import TensorProto

    model = onnx.load_model(path, load_external_data=False)
    onnx.checker.check_model(model, full_check=True)

    default_opsets = [item.version for item in model.opset_import if item.domain in {"", "ai.onnx"}]
    if default_opsets != [17]:
        raise OnnxValidationError(f"expected only default opset 17, got {default_opsets}")
    if len(model.graph.input) != 1 or len(model.graph.output) != 1:
        raise OnnxValidationError(
            f"expected one input and one output, got {len(model.graph.input)}/{len(model.graph.output)}"
        )

    input_info = model.graph.input[0]
    output_info = model.graph.output[0]
    input_contract = {"name": input_info.name, "shape": _shape(input_info)}
    output_contract = {"name": output_info.name, "shape": _shape(output_info)}
    if input_contract != EXPECTED_INPUT:
        raise OnnxValidationError(f"unexpected input contract: {input_contract}")
    if output_contract != EXPECTED_OUTPUT:
        raise OnnxValidationError(f"unexpected output contract: {output_contract}")
    if input_info.type.tensor_type.elem_type != TensorProto.FLOAT:
        raise OnnxValidationError("input_image must be FP32")
    if output_info.type.tensor_type.elem_type != TensorProto.FLOAT:
        raise OnnxValidationError("alpha must be FP32")
    external = [
        initializer.name
        for initializer in model.graph.initializer
        if initializer.data_location == TensorProto.EXTERNAL or initializer.external_data
    ]
    if external:
        raise OnnxValidationError(f"external tensor data is forbidden: {external[:5]}")
    if not _output_depends_on_sigmoid(model, output_info.name):
        raise OnnxValidationError("alpha output does not depend on an in-graph Sigmoid")

    return {
        "checker": "passed",
        "ir_version": model.ir_version,
        "opset": 17,
        "input": input_contract,
        "output": output_contract,
        "precision": "float32",
        "external_data": False,
        "sigmoid_in_graph": True,
        "node_count": len(model.graph.node),
        "initializer_count": len(model.graph.initializer),
    }


def create_cpu_session(path: Path) -> tuple[Any, dict[str, Any]]:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(
        str(path), sess_options=options, providers=["CPUExecutionProvider"]
    )
    inputs = session.get_inputs()
    outputs = session.get_outputs()
    if len(inputs) != 1 or inputs[0].name != EXPECTED_INPUT["name"]:
        raise OnnxValidationError("ONNX Runtime exposed an unexpected input contract")
    if list(inputs[0].shape) != EXPECTED_INPUT["shape"] or inputs[0].type != "tensor(float)":
        raise OnnxValidationError("ONNX Runtime input shape/type does not match the manifest")
    if len(outputs) != 1 or outputs[0].name != EXPECTED_OUTPUT["name"]:
        raise OnnxValidationError("ONNX Runtime exposed an unexpected output contract")
    if list(outputs[0].shape) != EXPECTED_OUTPUT["shape"] or outputs[0].type != "tensor(float)":
        raise OnnxValidationError("ONNX Runtime output shape/type does not match the manifest")
    return session, {
        "version": ort.__version__,
        "available_providers": ort.get_available_providers(),
        "active_providers": session.get_providers(),
        "graph_optimization": "ORT_ENABLE_ALL",
        "intra_op_threads": 1,
        "inter_op_threads": 1,
    }
