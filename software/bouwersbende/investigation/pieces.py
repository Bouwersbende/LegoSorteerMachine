"""Follows a piece: writes down what changed each time the engine reports it."""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from . import recorder

FIELDS = (
    "stage",
    "classification_status",
    "request_failed",
    "part_id",
    "color_id",
    "category_id",
    "confidence",
    "color_confidence",
    "too_big",
    "too_big_for_layer",
    "not_in_inventory",
    "high_value_routed",
    "intended_layer_index",
    "destination_bin",
    "tracked_global_id",
    "problems",
    "aborted",
    "dead",
)
REMEMBERED_PIECES = 200

_lock = threading.Lock()
_last: "OrderedDict[str, dict[str, Any]]" = OrderedDict()


def piece_changed(piece: Any) -> None:
    now = {}
    for name in FIELDS:
        value = getattr(piece, name, None)
        now[name] = list(value) if isinstance(value, (list, tuple)) else getattr(value, "value", value)
    with _lock:
        before = _last.pop(piece.uuid, None)
        _last[piece.uuid] = now
        while len(_last) > REMEMBERED_PIECES:
            _last.popitem(last=False)
    if before is None:
        changes = {name: value for name, value in now.items() if value not in (None, False, [])}
        recorder.record_event("piece_seen", changes, piece_uuid=piece.uuid)
        return
    changes = {name: value for name, value in now.items() if value != before[name]}
    if changes:
        recorder.record_event("piece_changed", changes, piece_uuid=piece.uuid)
