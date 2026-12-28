"""Set progress with pieces counted by hand and saved runs.

Extends Basically's ``SetProgressTracker``. In their class ``quantity_found``
is everything found for a part, and every rule that reads it (is a bag full,
what does Hive get) keeps working here because that stays true: a piece counted
by hand is added to ``quantity_found`` too. This class only remembers, per
part, how many of those came in by hand:

- ``quantity_by_hand``: found elsewhere (another bag, the floor)
- ``quantity_moved``: moved by hand out of a bin that is not a set's own
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

import local_state
from set_progress import SetProgressTracker

from . import saves

logger = logging.getLogger(__name__)

# How often, at most, a run's save file follows the counts while sorting.
SAVE_FILE_INTERVAL_SEC = 60.0
HAND_SOURCES = ("bins", "elsewhere")
# After this many names in a row come back empty, the source is taken to be
# out of reach.
NAME_LOOKUP_GIVE_UP_AFTER = 10


def _key(entry: dict[str, Any]) -> str:
    return f"{entry['color_id']}-{entry['part_num']}"


def _hand(entry: dict[str, Any]) -> int:
    return entry.get("quantity_by_hand", 0) + entry.get("quantity_moved", 0)


class SetTracker(SetProgressTracker):
    def __init__(self, set_inventories: dict[str, dict[str, Any]], artifact_hash: str):
        # Before super().__init__: that calls _load, which needs these.
        self._lock = threading.RLock()
        self._active_save_id: str | None = None
        self._file_token = 0  # the _state_token the save file holds
        self._last_file_write = 0.0
        super().__init__(set_inventories, artifact_hash)
        self._file_token = self._state_token

    # -- counting -----------------------------------------------------------

    def record(self, part_id: str, color_id: str, category_id: str) -> None:
        with self._lock:
            super().record(part_id, color_id, category_id)

    def count_by_hand(self, set_id: str, part_num: str, color_id: str, delta: int, source: str) -> None:
        """Count pieces the operator found (delta > 0), or take pieces back
        (delta < 0). Never more than the set needs, never below zero. A
        take-back comes off ``source`` first, then the other hand count, then
        what the machine sorted. Raises ValueError when nothing can change."""
        if source not in HAND_SOURCES:
            raise ValueError(f"source must be one of {HAND_SOURCES}")
        if not isinstance(delta, int) or delta == 0:
            raise ValueError("delta must be a non-zero whole number")
        fields = ["quantity_by_hand", "quantity_moved"]
        if source == "bins":
            fields.reverse()
        with self._lock:
            if set_id not in self._set_info:
                raise ValueError(f"No set {set_id} in the active profile")
            entry = next(
                (
                    e
                    for e in self._set_parts.get(set_id, [])
                    if e["part_num"] == str(part_num) and e["color_id"] == str(color_id)
                ),
                None,
            )
            if entry is None:
                raise ValueError(f"Set {set_id} has no part {part_num} in color {color_id}")
            if delta > 0:
                change = min(delta, entry["quantity_needed"] - entry["quantity_found"])
                if change <= 0:
                    raise ValueError("That part is already complete")
                entry[fields[0]] = entry.get(fields[0], 0) + change
            else:
                change = -min(-delta, entry["quantity_found"])
                if change == 0:
                    raise ValueError("No pieces of that part were found yet")
                left = -change
                for field in fields:
                    taken = min(left, entry.get(field, 0))
                    entry[field] = entry.get(field, 0) - taken
                    left -= taken
            entry["quantity_found"] += change
            self._set_info[set_id]["total_found"] += change
            self._changed()
            self.save()

    def settle_moved(self, in_other_bins: dict[str, int]) -> int:
        """Bins that are not a set's own were emptied: keep at most as many
        pieces of a part marked as moved as those bins still hold,
        {part_num: count}. The rest stay found, as counted by hand; left as
        moved they would hide new pieces that land there. Returns how many."""
        with self._lock:
            by_part: dict[str, list[dict[str, Any]]] = {}
            for entries in self._set_parts.values():
                for entry in entries:
                    if entry.get("quantity_moved", 0) > 0:
                        by_part.setdefault(entry["part_num"], []).append(entry)
            settled = 0
            for part_num, entries in by_part.items():
                excess = sum(e["quantity_moved"] for e in entries) - max(int(in_other_bins.get(part_num, 0)), 0)
                for entry in entries:
                    taken = min(max(excess, 0), entry["quantity_moved"])
                    entry["quantity_moved"] -= taken
                    entry["quantity_by_hand"] = entry.get("quantity_by_hand", 0) + taken
                    excess -= taken
                    settled += taken
            if settled:
                self._changed()
                self.save()
            return settled

    def _changed(self) -> None:
        self._dirty = True
        self._state_token += 1

    # -- reading ------------------------------------------------------------

    def set_ids(self) -> set[str]:
        with self._lock:
            return set(self._set_info)

    @property
    def artifact_hash(self) -> str:
        return self._artifact_hash

    @property
    def active_save_id(self) -> str | None:
        with self._lock:
            return self._active_save_id

    def get_progress(self) -> dict[str, Any]:
        with self._lock:
            progress = super().get_progress()
            progress["active_save_id"] = self._active_save_id
            for one in progress["sets"]:
                for part, entry in zip(one["parts"], self._set_parts.get(one["id"], [])):
                    part["quantity_sorted"] = entry["quantity_found"] - _hand(entry)
                    part["quantity_by_hand"] = entry.get("quantity_by_hand", 0)
                    part["quantity_moved"] = entry.get("quantity_moved", 0)
            return progress

    def get_sync_payload(self) -> dict[str, Any]:
        with self._lock:
            return super().get_sync_payload()

    def fill_color_names(self, names: dict[str, str]) -> None:
        with self._lock:
            for entries in self._set_parts.values():
                for entry in entries:
                    if not entry.get("color_name") and names.get(entry["color_id"]):
                        entry["color_name"] = names[entry["color_id"]]

    def fill_part_names(
        self, lookup: Callable[[str], str | None], *, give_up_after: int | None = NAME_LOOKUP_GIVE_UP_AFTER
    ) -> None:
        """Name the parts the inventory left without one. ``lookup`` can be
        slow, so call this off the control loop; the lock is not held in it."""
        with self._lock:
            unnamed = sorted(
                {e["part_num"] for entries in self._set_parts.values() for e in entries if not e.get("part_name")}
            )
        misses = 0
        for part_num in unnamed:
            try:
                name = lookup(part_num)
            except Exception:
                name = None
            if not name:
                misses += 1
                if give_up_after is not None and misses >= give_up_after:
                    return
                continue
            misses = 0
            with self._lock:
                for entries in self._set_parts.values():
                    for entry in entries:
                        if entry["part_num"] == part_num and not entry.get("part_name"):
                            entry["part_name"] = name

    # -- keeping the counts -------------------------------------------------

    def _snapshot(self) -> dict[str, Any]:
        """The counts as a save file holds them: "progress" is what the machine
        sorted, "by_hand" is [found elsewhere, moved from the bins]."""
        progress: dict[str, dict[str, int]] = {}
        by_hand: dict[str, dict[str, list[int]]] = {}
        for set_id, entries in self._set_parts.items():
            for entry in entries:
                progress.setdefault(set_id, {})[_key(entry)] = entry["quantity_found"] - _hand(entry)
                if _hand(entry):
                    by_hand.setdefault(set_id, {})[_key(entry)] = [
                        entry.get("quantity_by_hand", 0),
                        entry.get("quantity_moved", 0),
                    ]
        return {"progress": progress, "by_hand": by_hand}

    def _apply(self, snapshot: dict[str, Any]) -> bool:
        """Put a snapshot's counts on the parts, each capped at what the part
        needs; parts the profile does not have are dropped. Returns whether
        anything was found."""

        def table(name: str, set_id: str) -> dict[str, Any]:
            sets = snapshot.get(name)
            parts = sets.get(set_id) if isinstance(sets, dict) else None
            return parts if isinstance(parts, dict) else {}

        total = 0
        for set_id, info in self._set_info.items():
            progress, by_hand = table("progress", set_id), table("by_hand", set_id)
            info["total_found"] = 0
            for entry in self._set_parts.get(set_id, []):
                room = entry["quantity_needed"]
                hand = by_hand.get(_key(entry))
                hand = hand if isinstance(hand, list) and len(hand) == 2 else [0, 0]
                counts = []
                for value in (progress.get(_key(entry), 0), *hand):
                    counts.append(min(max(int(value or 0), 0), room))
                    room -= counts[-1]
                entry["quantity_found"] = sum(counts)
                entry["quantity_by_hand"], entry["quantity_moved"] = counts[1], counts[2]
                info["total_found"] += entry["quantity_found"]
            total += info["total_found"]
        return total > 0

    def _load(self) -> None:
        data = local_state.get_set_progress_state()
        if not isinstance(data, dict) or data.get("artifact_hash") != self._artifact_hash:
            return
        snapshot = {"progress": data.get("progress"), "by_hand": data.get("by_hand")}
        if data.get("progress_is_total") and isinstance(data.get("sorted"), dict):
            snapshot["progress"] = data["sorted"]
        active = data.get("active_save_id")
        self._active_save_id = active if isinstance(active, str) and active else None
        self._last_saved_at = float(data.get("updated_at") or 0.0)
        if self._apply(snapshot):
            self._state_token = 1

    def save(self) -> None:
        """Keep the counts in the machine's database and, now and then, in the
        run's save file."""
        with self._lock:
            if self._dirty or local_state.get_set_progress_state() is None:
                snapshot = self._snapshot()
                local_state.set_set_progress_state(
                    {
                        "artifact_hash": self._artifact_hash,
                        "updated_at": time.time(),
                        "active_save_id": self._active_save_id,
                        # Basically's own class reads "progress" as everything
                        # found, so it gets that; ours reads "sorted".
                        "progress_is_total": True,
                        "progress": {
                            set_id: {_key(e): e["quantity_found"] for e in entries}
                            for set_id, entries in self._set_parts.items()
                        },
                        "sorted": snapshot["progress"],
                        "by_hand": snapshot["by_hand"],
                    }
                )
                self._dirty = False
                self._last_saved_at = time.time()
            self._write_file(force=False)

    # -- saved runs ---------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        with self._lock:
            sets = [
                {
                    "id": set_id,
                    "set_num": info["set_num"],
                    "name": info["name"],
                    "found": info["total_found"],
                    "needed": info["total_needed"],
                }
                for set_id, info in self._set_info.items()
            ]
        return {"found": sum(s["found"] for s in sets), "needed": sum(s["needed"] for s in sets), "sets": sets}

    def _store(self, name: str | None = None) -> dict[str, Any]:
        """Write the counts into the active run's file, or into a new one."""
        counts = {"artifact_hash": self._artifact_hash, "progress": self._snapshot(), "summary": self.summary()}
        if self._active_save_id is not None and saves.exists(self._active_save_id):
            meta = saves.update_progress(self._active_save_id, **counts)
            if name is not None and name != meta["name"]:
                meta = saves.rename(self._active_save_id, name)
        else:
            meta = saves.create(name=name or saves.auto_name(), auto_named=name is None, **counts)
            self._active_save_id = meta["id"]
            self._dirty = True
        self._file_token = self._state_token
        self._last_file_write = time.time()
        return meta

    def _write_file(self, *, force: bool) -> dict[str, Any] | None:
        """Let the save file follow the counts. A failed write is logged,
        never raised: sorting goes on."""
        if self._active_save_id is None:
            if self.summary()["found"] == 0:
                return None
        elif self._file_token == self._state_token:
            return None
        elif not force and time.time() - self._last_file_write < SAVE_FILE_INTERVAL_SEC:
            return None
        try:
            meta = self._store()
        except Exception as exc:
            logger.warning("Writing the set progress save failed: %s", exc)
            return None
        if self._dirty:
            self.save()
        return meta

    def flush(self) -> None:
        with self._lock:
            self.save()
            self._write_file(force=True)

    def save_run(self, name: str | None = None) -> dict[str, Any]:
        """Save the counts as a run now. A name renames the run. Raises
        ValueError for an empty name, OSError when the file cannot be written."""
        cleaned = saves.clean_name(name) if name is not None else None
        with self._lock:
            meta = self._store(cleaned)
            self._dirty = True
            self.save()
            return meta

    def _close_run(self) -> dict[str, Any] | None:
        """Write the current run's file and return that run, if there is one.
        Raises OSError when counts would be lost because it cannot be written."""
        if self._active_save_id is None and self.summary()["found"] == 0:
            return None
        if self._active_save_id is not None and self._file_token == self._state_token:
            try:
                return saves.meta(self._active_save_id)
            except KeyError:
                pass
        return self._store()

    def start_new_run(self) -> dict[str, Any] | None:
        """Save the current run, then start from zero. Returns the saved run."""
        with self._lock:
            saved = self._close_run()
            self._apply({})
            self._active_save_id = None
            self._changed()
            self._file_token = self._state_token
            self.save()
            return saved

    def switch_to(self, save_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Load a saved run after saving the current one. Returns (the run
        loaded, the run left). Raises KeyError for an unknown save, ValueError
        for one whose sets are not in the active profile."""
        with self._lock:
            data = saves.get(save_id)
            snapshot = data.get("progress") if isinstance(data.get("progress"), dict) else {}
            listed = [s for s in (data.get("summary") or {}).get("sets", []) if isinstance(s, dict)]
            saved_sets = {str(s.get("id")) for s in listed} | set(snapshot.get("progress") or {})
            if saved_sets and not saved_sets & set(self._set_info):
                names = ", ".join(str(s.get("set_num") or s.get("id")) for s in listed) or "other sets"
                raise ValueError(
                    f"\"{data.get('name')}\" is for {names}, which the active sorting profile "
                    "does not have. Switch to that profile first."
                )
            left = self._close_run() if self._active_save_id != save_id else None
            self._apply(snapshot)
            self._active_save_id = save_id
            self._changed()
            self._file_token = self._state_token
            self._last_file_write = time.time()
            self.save()
            return saves.meta(save_id), left
