"""The angle of the first bin in older settings.

Older machine.toml files hold ``first_bin_center``: the middle of the first bin.
The engine reads it as the start of the first section, half a bin further, so
the chute aims next to the bin.
"""

from __future__ import annotations


def half_first_bin(section_width_deg: float) -> float:
    from irl.bin_layout import getBinLayout

    for layer in getBinLayout().layers:
        if layer.sections:
            return section_width_deg / (2 * max(1, len(layer.sections[0])))
    return section_width_deg / 2
