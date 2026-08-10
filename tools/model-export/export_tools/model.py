from __future__ import annotations

import os
import random
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import torch


def configure_determinism() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["PYTHONHASHSEED"] = "0"
    random.seed(9000)
    np.random.seed(9000)
    torch.manual_seed(9000)
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_float32_matmul_precision("highest")
    torch.use_deterministic_algorithms(True)


def load_reference_model(source_dir: Path) -> Any:
    previous_module_cache = os.environ.get("HF_MODULES_CACHE")
    try:
        with tempfile.TemporaryDirectory(prefix="bg-destroyer-hf-modules-") as cache:
            # Transformers copies local custom code before importing it. An isolated
            # cache prevents an older or attacker-controlled global cache entry from
            # satisfying this trust_remote_code load.
            os.environ["HF_MODULES_CACHE"] = cache
            from transformers import AutoModelForImageSegmentation

            model = AutoModelForImageSegmentation.from_pretrained(
                str(source_dir),
                trust_remote_code=True,
                local_files_only=True,
                torch_dtype=torch.float32,
            )
    finally:
        if previous_module_cache is None:
            os.environ.pop("HF_MODULES_CACHE", None)
        else:
            os.environ["HF_MODULES_CACHE"] = previous_module_cache
    model = model.to(device="cpu", dtype=torch.float32).eval()
    non_fp32 = [
        name
        for name, parameter in model.named_parameters()
        if parameter.is_floating_point() and parameter.dtype != torch.float32
    ]
    if non_fp32:
        raise RuntimeError(f"model contains non-FP32 floating parameters: {non_fp32[:5]}")
    return model


class FinalAlphaWrapper(torch.nn.Module):
    def __init__(self, model: torch.nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, input_image: torch.Tensor) -> torch.Tensor:
        final_logits = self.model(input_image)[-1]
        return torch.sigmoid(final_logits).to(dtype=torch.float32)


def register_deform_conv_exporter() -> None:
    import typing

    vendor_dir = Path(__file__).resolve().parent.parent / "vendor"
    sys.path.insert(0, str(vendor_dir))
    import deform_conv2d_onnx_exporter as exporter
    from torch import _C
    from torch.onnx import symbolic_helper

    def fixed_tensor_dim_size(tensor: Any, dim: int) -> int | None:
        tensor_dim_size = symbolic_helper._get_tensor_dim_size(tensor, dim)
        if tensor_dim_size is not None:
            return tensor_dim_size

        if dim not in {0, 2, 3}:
            return None
        tensor_type = typing.cast(_C.TensorType, tensor.type())
        strides = tensor_type.strides()
        if strides is None or len(strides) != 4 or any(value is None for value in strides):
            raise RuntimeError(
                f"cannot recover fixed tensor dimension {dim} from strides {strides}"
            )
        if dim == 3:
            return int(strides[2])
        if dim == 2:
            return int(strides[1] // strides[2])
        return int(strides[3])

    # This is the exact fixed-shape workaround used by the upstream export notebook,
    # applied in memory so the pinned third-party source remains unmodified.
    exporter.get_tensor_dim_size = fixed_tensor_dim_size
    exporter.register_deform_conv2d_onnx_op(
        use_gathernd=True, enable_openvino_patch=False
    )
