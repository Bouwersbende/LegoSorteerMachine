"""Whether rejected pieces go to a real bin, per machine in its machine.toml:

    [discard]
    enabled = true           # default: on with a fixed closed flap, else off
    accept_oversize = false  # the discard bin also takes pieces too big for a bin

Off is Basically's way: every flap opens and the piece falls into the bucket.
Read once when the machine homes, so a change needs a restart.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..hardware.settings import _config, _switch, fixed_flap


def enabled(config: Mapping[str, Any] | None = None) -> bool:
    config = _config(config)
    flap = fixed_flap(config)
    on = _switch(config, "discard", "enabled", flap)
    if flap and not on:
        raise ValueError(
            "machine.toml: a fixed closed flap needs the discard bin (discard.enabled). Without it "
            "a rejected piece falls into whatever bin the chute points at."
        )
    return on


def accept_oversize(config: Mapping[str, Any] | None = None) -> bool:
    return _switch(config, "discard", "accept_oversize", False)
