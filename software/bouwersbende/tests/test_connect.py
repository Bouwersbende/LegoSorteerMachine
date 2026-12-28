import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

from bouwersbende import connect

REPO = Path(__file__).resolve().parents[3]
SKIP = {"node_modules", ".venv", "__pycache__", ".svelte-kit", "build", "bouwersbende"}
KINDS = {".py", ".svelte", ".ts", ".cpp", ".h", ".txt", ".toml"}


def files_that_use_us() -> set[str]:
    found = set()
    for part in ("software/sorter/backend", "software/sorter/frontend/src/lib/components", "software/firmware"):
        for path in (REPO / part).rglob("*"):
            if path.suffix not in KINDS or not SKIP.isdisjoint(path.relative_to(REPO / part).parts):
                continue
            if path.is_file() and "bouwersbende" in path.read_text(encoding="utf-8", errors="ignore").lower():
                found.add(path.relative_to(REPO).as_posix())
    return found


def test_every_touched_file_is_listed():
    assert files_that_use_us() == set(connect.TOUCHED_FILES)


def test_a_failing_set_tracker_falls_back_to_basicallys(monkeypatch, caplog):
    from bouwersbende.sets import runtime
    from set_progress import SetProgressTracker

    monkeypatch.setattr(runtime, "SetTracker", MagicMock(side_effect=RuntimeError("broken")))
    with caplog.at_level(logging.ERROR):
        tracker = connect.set_tracker(MagicMock(), {}, "hash")
    assert type(tracker) is SetProgressTracker
    assert "sorting goes on without it" in caplog.text
