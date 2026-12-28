"""Every place where Basically's engine uses our code.

The engine imports only this module. Import a feature inside the function that
needs it, so that a feature nobody uses costs nothing.
"""

from __future__ import annotations

from typing import Any

# The Basically files that import this module, from the root of the repo.
# tests/test_connect.py fails when this list and the code differ.
TOUCHED_FILES = ("software/sorter/backend/main.py",)


def started(gc: Any) -> None:
    """The backend has its settings and is about to start."""
    gc.logger.info("Bouwersbende code is connected")
