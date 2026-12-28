"""Every place where Basically's engine uses our code.

The engine imports only this module. Import a feature inside the function that
needs it, so that a feature nobody uses costs nothing.

``sets`` and ``investigation`` must never stop the machine: when they fail here,
that is logged and sorting goes on as Basically made it. ``discard`` and
``hardware`` are the other way round: when they cannot do their job the machine
has to stop, so their errors are passed on.
"""

from __future__ import annotations

import functools
import logging
from typing import Any

logger = logging.getLogger(__name__)

# The Basically files that use our code, from the root of the repo.
# tests/test_connect.py fails when this list and the code differ.
TOUCHED_FILES = (
    "software/firmware/sorter_interface_firmware/CMakeLists.txt",
    "software/firmware/sorter_interface_firmware/Stepper.cpp",
    "software/firmware/sorter_interface_firmware/sorter_interface_firmware.cpp",
    "software/sorter/backend/classification/brickognize.py",
    "software/sorter/backend/coordinator.py",
    "software/sorter/backend/hardware/bus.py",
    "software/sorter/backend/hardware/sorter_interface.py",
    "software/sorter/backend/hardware_settings/chute.py",
    "software/sorter/backend/irl/config.py",
    "software/sorter/backend/main.py",
    "software/sorter/backend/pyproject.toml",
    "software/sorter/backend/server/api.py",
    "software/sorter/backend/server/routers/bins.py",
    "software/sorter/backend/server/routers/chute.py",
    "software/sorter/backend/subsystems/classification_channel/state_machine.py",
    "software/sorter/backend/subsystems/classification_channel/two_piece/channel_clear.py",
    "software/sorter/backend/subsystems/distribution/state_machine.py",
    "software/sorter/backend/tests/test_settings_survive_restart.py",
    "software/sorter/backend/utils/event.py",
    "software/sorter/backend/vision/ml/onnx.py",
    "software/sorter/frontend/src/lib/components/AppHeader.svelte",
)


def started(gc: Any) -> None:
    """The backend has its settings and is about to start."""
    from .hardware import settings
    from .investigation import recorder

    recorder.enabled = True
    if settings.fixed_flap():
        gc.disable_servos = True
        gc.logger.info("One layer with a fixed closed flap: no servos are used")
    gc.logger.info("Bouwersbende code is connected")


def stopping(gc: Any) -> None:
    """The backend is shutting down."""
    from .investigation import recorder
    from .sets import runtime

    _try("closing the investigation recording", recorder.stop)

    _try("saving the set counts", runtime.flush)


def add_routes(app: Any) -> None:
    """Our web addresses, all under /api/bouwersbende."""
    from .discard.api import router as discard
    from .investigation.api import router as investigation
    from .sets.api import router as sets

    app.include_router(sets)
    app.include_router(investigation)
    app.include_router(discard)


# -- sets -------------------------------------------------------------------


def set_tracker(gc: Any, set_inventories: dict[str, Any], artifact_hash: str) -> Any:
    """What counts the pieces of each set: ours, or Basically's when ours fails."""
    from .sets.runtime import make_tracker

    tracker = _try("counting sets our way", make_tracker, gc, set_inventories, artifact_hash)
    if tracker is None:
        from set_progress import SetProgressTracker

        tracker = SetProgressTracker(set_inventories, artifact_hash)
    return tracker


def empties_bins(clear: Any) -> Any:
    """Wraps the engine's functions that empty bins: afterwards the pieces
    marked as moved out of those bins are settled."""

    @functools.wraps(clear)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = clear(*args, **kwargs)
        from server import shared_state

        from .sets.bins import bins_emptied

        _try("settling the moved pieces", bins_emptied, shared_state.gc_ref)
        return result

    return wrapper


# -- investigation ------------------------------------------------------------


def cameras_started(gc: Any, camera_service: Any) -> None:
    """The cameras run: record the classification camera while sorting."""

    def start() -> None:
        from .investigation import recorder

        capture = camera_service.get_capture_thread_for_role("classification_channel")
        recorder.start(capture, gc.run_id, gc.logger)

    _try("the investigation recording", start)


def piece_changed(piece: Any) -> None:
    """The engine reports a piece's state."""
    from .investigation import pieces

    _try("following a piece", pieces.piece_changed, piece)


def motor_command(command: dict[str, Any]) -> None:
    """A motor got a command."""
    from .investigation import recorder

    _try("recording a motor command", recorder.record_motor_command, command)


def brickognize_request(post: Any, *, piece_uuid: str | None, label: str | None) -> Any:
    """``requests.post`` for a Brickognize question, with the evidence kept."""
    from .investigation.brickognize import recorded

    return recorded(post, piece_uuid=piece_uuid, label=label)


def chute_class() -> type:
    """The class that drives the chute."""
    from .investigation.chute import RecordingChute

    return RecordingChute


# -- hardware -----------------------------------------------------------------


def has_own_driver(motor: str) -> bool:
    """Whether this motor has its own step/dir driver, which cannot answer."""
    from .hardware import settings

    return motor == "chute" and settings.chute_has_own_driver()


def configure_own_driver(*args: Any) -> None:
    from .hardware.chute_driver import configure

    configure(*args)


def usb_ids(basically: int) -> tuple[int, ...]:
    """USB product ids of a control board: Basically's Pico, and our Pico 2."""
    return (basically, 0x0009)


def detection_runtime(**kwargs: Any) -> Any:
    """What runs the detection model: the Orange Pi's chip or the NVIDIA card."""
    from .hardware.detection import runtime

    return runtime(**kwargs)


def half_first_bin(section_width_deg: float) -> float:
    from .hardware.chute_angle import half_first_bin as half

    return half(section_width_deg)


# -- discard ------------------------------------------------------------------


def has_discard_bin() -> bool:
    """Whether rejected pieces go to a real bin on this machine."""
    from .discard import settings

    return settings.enabled()


def before_first_movement(gc: Any, irl: Any) -> None:
    """The motors are ready and nothing has moved yet."""
    from .discard.startup import before_first_movement as check

    check(gc, irl)


def positioning_class() -> type:
    """What picks a bin for a piece and aims the chute and flaps at it."""
    from .discard.positioning import DiscardPositioning

    return DiscardPositioning


def classification_channel_class() -> type:
    from .discard.sweep import DiscardClassificationChannel

    return DiscardClassificationChannel


def aim_at_discard_bin(gc: Any, irl: Any) -> bool:
    """Before the channel turns itself empty. False: this machine has no
    discard bin, so open every flap. Raises when the bin cannot be reached."""
    if not has_discard_bin():
        return False
    from .discard.sweep import aim

    aim(gc, irl)
    return True


def _try(what: str, action: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return action(*args, **kwargs)
    except Exception:
        logger.exception("Bouwersbende: %s failed; sorting goes on without it", what)
        return None
