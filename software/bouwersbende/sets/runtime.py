"""Makes the machine's set tracker and keeps it on the right profile."""

from __future__ import annotations

import os
import threading
from typing import Any

from .tracker import SetTracker

_current: SetTracker | None = None
_followed: tuple[str, float] | None = None  # the profile file last read, and its time


def make_tracker(gc: Any, set_inventories: dict[str, Any], artifact_hash: str) -> SetTracker:
    """The tracker for a profile's sets; the one it replaces is saved first."""
    global _current
    if _current is not None:
        _current.flush()
    _current = SetTracker(set_inventories, artifact_hash)
    _name_parts(gc, _current)
    return _current


def flush() -> None:
    if _current is not None:
        _current.flush()


def follow_profile(gc: Any) -> SetTracker | None:
    """The tracker of the active profile. Once the machine is homed the
    coordinator keeps it; before that this does, so the Sets page works."""
    from server import shared_state

    tracker = getattr(gc, "set_progress_tracker", None)
    if shared_state.controller_ref is not None:
        return tracker if isinstance(tracker, SetTracker) else None
    global _followed
    path = str(gc.sorting_profile_path)
    seen = (path, os.path.getmtime(path) if os.path.exists(path) else 0.0)
    if seen == _followed:
        return tracker if isinstance(tracker, SetTracker) else None
    from sorting_profile import mkSortingProfile

    profile = mkSortingProfile(gc)
    if not (profile.is_set_based and profile.set_inventories):
        gc.set_progress_tracker = None
    elif not isinstance(tracker, SetTracker) or tracker.artifact_hash != profile.artifact_hash:
        gc.set_progress_tracker = make_tracker(gc, profile.set_inventories, profile.artifact_hash)
    _followed = seen
    return gc.set_progress_tracker


def _known_names() -> tuple[dict[str, str], dict[str, str]]:
    """Part and color names of the pieces this machine has sorted."""
    import piece_records

    def read(conn: Any, kind: str) -> dict[str, str]:
        return {
            str(row[0]): str(row[1])
            for row in conn.execute(
                f"SELECT {kind}_id, MAX({kind}_name) FROM piece_records "
                f"WHERE {kind}_id IS NOT NULL AND {kind}_name IS NOT NULL AND {kind}_name != '' GROUP BY {kind}_id"
            )
        }

    with piece_records._connection() as conn:
        return read(conn, "part"), read(conn, "color")


def _name_parts(gc: Any, tracker: SetTracker) -> None:
    """Part lists often hold numbers only. Name them on a thread: first from
    pieces sorted here before, then from Hive's catalog when there is one."""

    def from_hive(part_num: str) -> str | None:
        import hive_metadata

        metadata = hive_metadata.getPieceMetadata(gc, part_num)
        name = metadata.get("name") if isinstance(metadata, dict) else None
        return name if isinstance(name, str) and name.strip() else None

    def run() -> None:
        try:
            import hive_metadata

            parts, colors = _known_names()
            tracker.fill_color_names(colors)
            tracker.fill_part_names(parts.get, give_up_after=None)
            if hive_metadata.getPrimaryHiveTarget() is not None:
                tracker.fill_part_names(from_hive)
        except Exception as exc:
            gc.logger.warning(f"Naming the set parts failed: {exc}")

    threading.Thread(target=run, daemon=True, name="set-part-names").start()
