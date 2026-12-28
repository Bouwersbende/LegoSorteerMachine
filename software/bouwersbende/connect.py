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
    "software/sorter/backend/coordinator.py",
    "software/sorter/backend/main.py",
    "software/sorter/backend/server/api.py",
    "software/sorter/backend/server/routers/bins.py",
    "software/sorter/frontend/src/lib/components/AppHeader.svelte",
)


def started(gc: Any) -> None:
    """The backend has its settings and is about to start."""
    gc.logger.info("Bouwersbende code is connected")


def stopping(gc: Any) -> None:
    """The backend is shutting down."""
    from .sets import runtime

    _try("saving the set counts", runtime.flush)


def add_routes(app: Any) -> None:
    """Our web addresses, all under /api/bouwersbende."""
    from .sets.api import router

    app.include_router(router)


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


def _try(what: str, action: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return action(*args, **kwargs)
    except Exception:
        logger.exception("Bouwersbende: %s failed; sorting goes on without it", what)
        return None
