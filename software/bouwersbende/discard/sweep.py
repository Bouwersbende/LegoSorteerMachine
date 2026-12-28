"""Turning the classification channel empty, with the discard bin below it.

Basically opens every flap first, so that everything falls into the bucket. On
a machine with a discard bin the chute has to point there before the channel
turns. When that fails nothing turns.
"""

from __future__ import annotations

import time
from typing import Any

from hardware.fault import HardwareFault
from subsystems.classification_channel.two_piece.channel_clear import ChannelClearResult
from subsystems.classification_channel.two_piece.flow import TwoPieceClassificationChannel

from ..hardware.settings import fixed_flap
from . import settings
from .bin import NoDiscardBin, find

TITLE = "Cannot reach the discard bin"
SETTLE_S = 2.0


def aim(gc: Any, irl: Any) -> tuple[int, int, int]:
    """Point the chute at the discard bin, with the flaps set for it."""
    chute = irl.chute
    if gc.disable_chute or not chute.homed:
        raise HardwareFault(TITLE, "The chute is not homed. Home the machine first.")
    flap = fixed_flap()
    if gc.disable_servos and not flap:
        raise HardwareFault(TITLE, "The flap servos are switched off.")
    try:
        address = find(irl.distribution_layout, chute)
    except NoDiscardBin as why:
        raise HardwareFault(
            TITLE, f"{why} Or take every piece off the classification channel by hand. Then home the machine again."
        ) from why
    if not flap:
        _set_flaps(irl.servos, address.layer_index)
    _wait("the chute", lambda: chute.stepper.stopped)
    angle = chute.getAngleForBin(address)
    if angle is None or chute.moveToAngleBlocking(angle, timeout_buffer_ms=1500) is None:
        raise HardwareFault(TITLE, "The chute did not get to the discard bin. Check that it turns freely.")
    return address.layer_index, address.section_index, address.bin_index


def _set_flaps(servos: Any, layer_index: int) -> None:
    """The flap of the discard layer closed, every flap above it open. Flaps
    below it do not matter."""
    if layer_index >= len(servos):
        raise HardwareFault(TITLE, f"Layer {layer_index + 1} has no servo.")
    used = servos[: layer_index + 1]
    for index, servo in enumerate(used):
        name = f"the flap of layer {index + 1}"
        if not getattr(servo, "available", True) or not getattr(servo, "is_calibrated", True):
            raise HardwareFault(TITLE, f"The servo of {name} is not available or not calibrated.")
        _wait(name, lambda: servo.stopped)
        close = index == layer_index
        speed = getattr(servo, "apply_close_speed" if close else "apply_open_speed", None)
        if speed is not None:
            speed()
        if (servo.close() if close else servo.open()) is False:
            raise HardwareFault(TITLE, f"The servo refused to move {name}.")
    _wait("the flaps", lambda: all(servo.stopped for servo in used))


def _wait(what: str, done: Any) -> None:
    deadline = time.monotonic() + SETTLE_S
    while not done():
        if time.monotonic() > deadline:
            raise HardwareFault(TITLE, f"Waiting for {what} to stop took too long.")
        time.sleep(0.02)


class DiscardClassificationChannel(TwoPieceClassificationChannel):
    """Clears a stuck channel into the discard bin."""

    _sweeping_to: tuple[int, int, int] | None = None

    def attemptStallAutoClear(self, *, max_output_deg: float) -> ChannelClearResult:
        if not settings.enabled():
            return super().attemptStallAutoClear(max_output_deg=max_output_deg)
        try:
            # First, because the engine writes the piece off before it turns.
            self._sweeping_to = aim(self.gc, self.irl)
            return super().attemptStallAutoClear(max_output_deg=max_output_deg)
        except HardwareFault as fault:
            self.logger.error(f"Clearing the channel: {fault.title}. {fault.message}")
            return ChannelClearResult(False, True, 0.0, "no_discard_bin")
        finally:
            self._sweeping_to = None

    def _commitToDistribution(self, tp: Any) -> None:
        if self._sweeping_to is not None and tp.known_object is not None:
            tp.known_object.destination_bin = self._sweeping_to
        super()._commitToDistribution(tp)
