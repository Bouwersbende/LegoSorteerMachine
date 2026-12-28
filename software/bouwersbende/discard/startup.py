"""Checks and homing before anything on the machine moves."""

from __future__ import annotations

from typing import Any

from hardware.fault import HardwareFault

from ..hardware.settings import fixed_flap
from . import settings


def before_first_movement(gc: Any, irl: Any) -> None:
    if fixed_flap():
        used = [i for i, layer in enumerate(irl.distribution_layout.layers) if getattr(layer, "enabled", True)]
        if used != [0]:
            raise HardwareFault(
                "The fixed flap does not fit the bin layout",
                "With a fixed closed flap only layer 1 can be used. Switch the other layers off on the Bins page.",
            )
    if settings.enabled() and not gc.disable_chute:
        # The classification channel may turn itself empty while it aligns, so
        # the chute has to know where it is before that.
        gc.logger.info("Homing the chute first, for the discard bin")
        if not irl.chute.home():
            raise HardwareFault("Chute homing failed", "Check that the chute turns freely, then home the machine again.")
