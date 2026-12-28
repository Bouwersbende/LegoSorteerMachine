"""Basically's chute, which also writes down where it was sent."""

from __future__ import annotations

import logging
from typing import Any

from subsystems.distribution.chute import Chute

from . import recorder

logger = logging.getLogger(__name__)


class RecordingChute(Chute):
    def moveToAngle(self, target: float, max_speed: int | None = None) -> int | None:
        estimated_ms = super().moveToAngle(target, max_speed)
        kind = "chute_move" if estimated_ms is not None else "chute_move_refused"
        _record(kind, {"target_angle_deg": round(target, 2), "estimated_ms": estimated_ms})
        return estimated_ms

    def moveToBin(self, address: Any) -> int | None:
        bin_id = [address.layer_index, address.section_index, address.bin_index]
        _record("chute_to_bin", {"bin": bin_id})
        return super().moveToBin(address)


def _record(kind: str, data: dict[str, Any]) -> None:
    try:
        recorder.record_event(kind, data)
    except Exception:
        logger.exception("Recording %s failed; sorting goes on", kind)
