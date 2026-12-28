"""The chute on its own step/dir driver (DM542, TB6600), which cannot answer.

Basically's start-up asks every TMC2209 how many settings it took. This driver
has no such connection, so it would fail there. Its current and microsteps are
set with the switches on the driver; keep the microsteps in machine.toml equal
to them, because the angles are worked out from that.
"""

from __future__ import annotations

from typing import Any, Callable

from hardware.bus import MCUBusError
from hardware_settings.steppers import applyStepperSettings

FIELDS = ("stealthchop", "microsteps", "irun", "inverted")


def configure(gc: Any, stepper: Any, label: str, stepper_config: Any, settings: Any,
              send: Callable[..., Any]) -> None:
    """``send`` is the engine's own: it tries again and stops start-up on failure."""

    def run(action: str, command: Callable[[], Any]) -> Any:
        return send(gc, label, action, command)

    applyStepperSettings(stepper, settings, fields=FIELDS, run=run)
    stepper.stallguard_enabled = False

    def no_answer(_address: int) -> int:
        raise MCUBusError(f"The {label} motor has its own step/dir driver, which cannot be read.")

    # Nothing may wait for an answer that never comes while the chute moves.
    stepper.read_driver_register = no_answer
    if stepper_config is not None:
        speed = stepper_config.default_steps_per_second
        acceleration = stepper_config.acceleration_microsteps_per_second_sq
        run(f"set speed limits 16..{speed}", lambda: stepper.set_speed_limits(16, speed))
        stepper.set_default_acceleration(acceleration)
        run(f"set acceleration={acceleration}", lambda: stepper.set_acceleration(acceleration))
    gc.logger.info(
        f"Stepper '{label}' configured: own step/dir driver, {settings.microsteps} microsteps, "
        "no stall detection"
    )
