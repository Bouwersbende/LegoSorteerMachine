"""Web addresses to see and choose the discard bin."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import settings

router = APIRouter(prefix="/api/bouwersbende/discard")


class Bin(BaseModel):
    layer_index: int
    section_index: int
    bin_index: int


@router.get("")
def get_discard() -> dict[str, Any]:
    from server.routers.bins import _current_bin_categories
    from sorting_profile import MISC_CATEGORY

    return {
        "enabled": settings.enabled(),
        "bins": [
            {
                "layer_index": layer_index,
                "section_index": section_index,
                "bin_index": bin_index,
                "category_ids": [c for c in categories if c != MISC_CATEGORY],
                "is_discard": MISC_CATEGORY in categories,
            }
            for layer_index, layer in enumerate(_current_bin_categories())
            for section_index, section in enumerate(layer)
            for bin_index, categories in enumerate(section)
        ],
    }


@router.post("")
def choose_discard(payload: Bin) -> dict[str, Any]:
    """Make this the discard bin. Its other categories stay."""
    from server.routers.bins import assign_bin_categories
    from sorting_profile import MISC_CATEGORY

    if not settings.enabled():
        raise HTTPException(status_code=409, detail="This machine has no discard bin: set discard.enabled in machine.toml.")
    where = payload.model_dump()
    chosen = next((b for b in get_discard()["bins"] if all(b[k] == v for k, v in where.items())), None)
    if chosen is None:
        raise HTTPException(status_code=404, detail="That bin does not exist.")
    assign_bin_categories(**where, category_ids=[*chosen["category_ids"], MISC_CATEGORY])
    return get_discard()
