"""Finds pieces on a PC with an NVIDIA card, besides the Orange Pi's own chip.

The model file decides: ``.rknn`` runs on the Orange Pi, ``.onnx`` on the card.
"""

from __future__ import annotations

import logging
import os
import shutil
from typing import Any

from perception.runtime import RknnYoloRuntime

logger = logging.getLogger(__name__)
CUDA = "CUDAExecutionProvider"


class OnnxYoloRuntime(RknnYoloRuntime):
    """What Basically's runtime does, with an ONNX model."""

    __slots__ = ()

    def __init__(
        self,
        *,
        model_path: Any,
        imgsz: int,
        core_mask_name: str,
        conf_threshold: float = 0.25,
        iou_threshold: float = 0.45,
    ) -> None:
        from vision.ml.onnx import OnnxYoloProcessor

        self._core_mask_name = core_mask_name
        self._model_path = model_path
        self._imgsz = int(imgsz)
        self._conf_threshold = float(conf_threshold)
        self._iou_threshold = float(iou_threshold)
        self._processor = OnnxYoloProcessor(
            model_path=model_path,
            imgsz=imgsz,
            conf_threshold=conf_threshold,
            iou_threshold=iou_threshold,
        )
        # Load it now: whether the card is used shows at start-up, not when the
        # first piece comes by.
        used = self._processor._ensure_session().get_providers()
        if CUDA in used:
            logger.info("Detection runs on the NVIDIA card: %s", model_path)
        elif has_nvidia_card():
            logger.warning(
                "This PC has an NVIDIA card, but detection runs on the normal processor (%s), which is much "
                "slower. Check the NVIDIA driver, CUDA 12 and cuDNN 9.",
                ", ".join(used),
            )


def runtime(*, model_path: Any, **kwargs: Any) -> RknnYoloRuntime:
    kind = str(model_path).lower().rsplit(".", 1)[-1]
    if kind == "onnx":
        return OnnxYoloRuntime(model_path=model_path, **kwargs)
    return RknnYoloRuntime(model_path=model_path, **kwargs)


def has_nvidia_card() -> bool:
    return os.path.exists("/proc/driver/nvidia/version") or shutil.which("nvidia-smi") is not None
