"""Web addresses of the Sets page: counting by hand, runs, other bins."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from . import bins, runtime, saves
from .tracker import SetTracker

router = APIRouter(prefix="/api/bouwersbende/sets")


class ByHand(BaseModel):
    set_id: str
    part_num: str
    color_id: str
    delta: int  # found (positive) or taken back (negative)
    source: str = "elsewhere"  # or "bins": moved out of a bin that is not a set's


class RunName(BaseModel):
    name: str | None = None


def _tracker(required: bool = True) -> SetTracker | None:
    from server import shared_state

    tracker = runtime.follow_profile(shared_state.gc_ref) if shared_state.gc_ref is not None else None
    if tracker is None and required:
        raise HTTPException(status_code=409, detail="The active sorting profile has no sets.")
    return tracker


def _answer(tracker: SetTracker | None, message: str | None = None, *, changed: bool = False) -> dict[str, Any]:
    if changed:
        from server.set_progress_sync import getSetProgressSyncWorker

        getSetProgressSyncWorker().notify()
    return {
        "is_set_based": tracker is not None,
        "progress": tracker.get_progress() if tracker is not None else None,
        "message": message,
    }


@router.get("")
def get_sets() -> dict[str, Any]:
    return _answer(_tracker(required=False))


@router.post("/by-hand")
def count_by_hand(payload: ByHand) -> dict[str, Any]:
    tracker = _tracker()
    try:
        tracker.count_by_hand(payload.set_id, payload.part_num, payload.color_id, payload.delta, payload.source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _answer(tracker, changed=True)


@router.post("/new-run")
def new_run() -> dict[str, Any]:
    """Save the current run, set every count to zero and empty every bin (the
    bins keep their categories)."""
    from server.routers.bins import clear_bin_contents

    tracker = _tracker()
    try:
        saved = tracker.start_new_run()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Nothing was reset: saving the current run failed ({exc}).") from exc
    message = f'Saved "{saved["name"]}" and started a new run.' if saved else "Started a new run."
    try:
        clear_bin_contents(scope="all")
        message += " Every bin is empty now."
    except Exception as exc:
        message += f" Emptying the bins failed ({exc}); empty them on the Bins page."
    return _answer(tracker, message, changed=True)


@router.get("/other-bins")
def get_other_bins() -> dict[str, Any]:
    return {"bins": bins.other_bins(_tracker().set_ids())}


@router.post("/other-bins/empty")
def empty_other_bins() -> dict[str, Any]:
    """Clear what is on record for the bins that are not a set's own, so their
    pieces can go through the machine again. Set progress stays."""
    from server.routers.bins import clear_bin_contents

    tracker = _tracker()
    targets = bins.other_bins(tracker.set_ids())
    if not targets:
        raise HTTPException(status_code=409, detail="Every bin with a category is a set's own: there is no other bin to empty.")
    for target in targets:
        clear_bin_contents(scope="bin", **{k: target[k] for k in ("layer_index", "section_index", "bin_index")})
    pieces = sum(target["piece_count"] for target in targets)
    return _answer(
        tracker,
        f"Emptied {len(targets)} bin{'s' if len(targets) != 1 else ''} ({pieces} pieces). "
        "Put them through the machine again; set progress stays as it is.",
        changed=True,
    )


@router.get("/runs")
def list_runs() -> dict[str, Any]:
    tracker = _tracker(required=False)
    profile_sets = tracker.set_ids() if tracker is not None else set()

    def loadable(save: dict[str, Any]) -> bool:
        sets = (save.get("summary") or {}).get("sets", [])
        return bool({str(s.get("id")) for s in sets if isinstance(s, dict)} & profile_sets)

    return {
        "saves": [save | {"loadable": loadable(save)} for save in saves.list_saves()],
        "active_save_id": tracker.active_save_id if tracker is not None else None,
        "folder": str(saves.saves_dir()),
    }


@router.post("/runs")
def save_run(payload: RunName) -> dict[str, Any]:
    tracker = _tracker()
    try:
        saved = tracker.save_run(payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Writing the save failed: {exc}") from exc
    return _answer(tracker, f'Saved as "{saved["name"]}".')


@router.post("/runs/import")
async def import_run(request: Request) -> dict[str, Any]:
    """Add a save file (the JSON as the body) and load it when its sets are in
    the active profile; the run loaded now is saved first."""
    body = await request.body()
    if len(body) > saves.IMPORT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="That file is too large to be a set progress save.")
    try:
        imported = await run_in_threadpool(saves.import_save, json.loads(body))
    except ValueError as exc:
        detail = "That file is not JSON, so not a set progress save." if isinstance(exc, json.JSONDecodeError) else str(exc)
        raise HTTPException(status_code=400, detail=detail) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Writing the save failed: {exc}") from exc
    name = imported["name"]
    tracker = await run_in_threadpool(_tracker, False)
    if tracker is None:
        return _answer(None, f'Imported "{name}". Switch to a sorting profile with its sets to load it.')
    try:
        _loaded, left = await run_in_threadpool(tracker.switch_to, imported["id"])
    except (OSError, ValueError) as exc:
        return _answer(tracker, f'Imported "{name}" without loading it: {exc}')
    before = f'Saved "{left["name"]}", then imported' if left else "Imported"
    return _answer(tracker, f'{before} and loaded "{name}".', changed=True)


@router.post("/runs/{save_id}/load")
def load_run(save_id: str) -> dict[str, Any]:
    tracker = _tracker()
    try:
        loaded, left = tracker.switch_to(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="That save is gone.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Not loaded: saving the current run failed ({exc}).") from exc
    before = f'Saved "{left["name"]}", then loaded' if left else "Loaded"
    return _answer(tracker, f'{before} "{loaded["name"]}".', changed=True)


@router.get("/runs/{save_id}/file")
def download_run(save_id: str) -> Response:
    try:
        data = saves.get(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="That save is gone.") from exc
    return Response(
        content=json.dumps(data, indent=1, sort_keys=True),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{saves.file_name(data)}"'},
    )


@router.patch("/runs/{save_id}")
def rename_run(save_id: str, payload: RunName) -> dict[str, Any]:
    try:
        return saves.rename(save_id, payload.name or "")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="That save is gone.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/runs/{save_id}")
def delete_run(save_id: str) -> dict[str, Any]:
    tracker = _tracker(required=False)
    if tracker is not None and tracker.active_save_id == save_id:
        raise HTTPException(status_code=409, detail="This run is loaded now. Load another run or start a new one first.")
    try:
        saves.delete(save_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="That save is gone.") from exc
    return {"ok": True}
