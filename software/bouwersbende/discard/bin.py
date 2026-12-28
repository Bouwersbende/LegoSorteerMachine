"""Finds the discard bin: the bin that has the category ``misc``."""

from __future__ import annotations

from typing import Any, Callable

from sorting_profile import MISC_CATEGORY
from subsystems.distribution.chute import BinAddress


class NoDiscardBin(Exception):
    """There is no discard bin to use now; the text says why and what to do."""


def find(layout: Any, chute: Any, usable: Callable[[int], bool] = lambda _layer: True) -> BinAddress:
    from bin_contents import get_current_bin_piece_counts

    why = "No bin is the discard bin. Choose one on the Sets page."
    counts = None
    for layer_index, layer in enumerate(layout.layers):
        for section_index, section in enumerate(layer.sections):
            for bin_index, bin_ in enumerate(section.bins):
                if MISC_CATEGORY not in bin_.category_ids:
                    continue
                address = BinAddress(layer_index, section_index, bin_index)
                if not getattr(layer, "enabled", True) or not getattr(section, "enabled", True):
                    why = "The discard bin is in a layer or section that is switched off."
                    continue
                if not chute.isBinReachable(address):
                    why = "The chute cannot reach the discard bin."
                    continue
                if not usable(layer_index):
                    why = "The flap of the discard bin's layer does not work."
                    continue
                if counts is None:
                    counts = get_current_bin_piece_counts()
                limit = getattr(layer, "max_pieces_per_bin", None)
                if limit is not None and counts.get((layer_index, section_index, bin_index), 0) >= limit:
                    why = "The discard bin is full. Empty it, also on the Bins page."
                    continue
                return address
    raise NoDiscardBin(why)
