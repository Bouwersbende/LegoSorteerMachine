"""The bins that are not a set's own (Overig, Discard)."""

from __future__ import annotations

from collections import Counter
from typing import Any


def other_bins(set_ids: set[str]) -> list[dict[str, Any]]:
    """Bins with categories, none of them a set's, and how many pieces are in."""
    from server.routers import bins as router

    counts = {
        (b.get("layer_index"), b.get("section_index"), b.get("bin_index")): int(b.get("piece_count") or 0)
        for b in router.get_bin_contents().get("bins") or []
    }
    return [
        {
            "layer_index": layer,
            "section_index": section,
            "bin_index": index,
            "category_ids": [str(c) for c in categories],
            "piece_count": counts.get((layer, section, index), 0),
        }
        for layer, sections in enumerate(router._current_bin_categories())
        for section, bins in enumerate(sections)
        for index, categories in enumerate(bins)
        if categories and not {str(c) for c in categories} & set_ids
    ]


def pieces_in_other_bins(set_ids: set[str]) -> list[dict[str, Any]]:
    """What the machine put in those bins, one row per bin, part and color."""
    from server.routers import bins as router

    return [
        {
            "layer_index": b.get("layer_index"),
            "section_index": b.get("section_index"),
            "bin_index": b.get("bin_index"),
            "part_id": str(item["part_id"]),
            "color_id": str(item.get("color_id") if item.get("color_id") is not None else ""),
            "count": int(item.get("count") or 0),
        }
        for b in router.get_bin_contents().get("bins") or []
        for item in b.get("items") or []
        if item.get("part_id") and str(item.get("category_id")) not in set_ids
    ]


def bins_emptied(gc: Any) -> None:
    from .tracker import SetTracker

    tracker = getattr(gc, "set_progress_tracker", None)
    if not isinstance(tracker, SetTracker):
        return
    remaining: Counter[str] = Counter()
    for row in pieces_in_other_bins(tracker.set_ids()):
        remaining[row["part_id"]] += row["count"]
    tracker.settle_moved(dict(remaining))
