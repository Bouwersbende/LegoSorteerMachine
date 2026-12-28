"""Aims the chute at the discard bin where Basically lets a piece fall through.

Basically opens every flap for a piece without a bin and drops it at once. Here
that moment picks the discard bin, and the drop waits until the chute is there.
Without a usable discard bin the piece stays on the channel and the machine
asks for help: it never falls into a customer's bin.
"""

from __future__ import annotations

import time
from typing import Any

import incidents
from bouwersbende.investigation import recorder
from incidents.kinds import KINDS, IncidentKind
from subsystems.distribution.positioning import Positioning
from subsystems.distribution.states import DistributionState
from utils.event import knownObjectToEvent

from . import settings
from .bin import NoDiscardBin, find

INCIDENT = "discard_bin_unavailable"
KINDS.setdefault(INCIDENT, IncidentKind(
    INCIDENT,
    title="A rejected piece has nowhere to go",
    todo="{reason} Or take the piece off the channel. Then press Done.",
    actions=("done",),
))
# After Done the machine runs this long before it asks again, so that it can
# see that the piece was taken off.
QUIET_S = 10.0
RETRY_S = 1.0


class DiscardPositioning(Positioning):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._discard_on = settings.enabled()
        self._discard_oversize = settings.accept_oversize()
        self._discard_to = None
        self._held: str | None = None  # the piece we asked help for
        self._quiet_until: float | None = None
        self._retry_at = 0.0

    def step(self) -> DistributionState | None:
        piece = self._waiting_piece()
        with recorder.piece_scope(piece.uuid if piece is not None else None):
            if not self._discard_on:
                return super().step()
            return self._step(piece)

    def _waiting_piece(self) -> Any:
        if self._piece is not None:
            return self._piece
        transport = self.shared.transport
        return transport.getPieceForDistributionPositioning() if transport is not None else None

    def _step(self, piece: Any) -> DistributionState | None:
        if self._phase == "init" and time.monotonic() < self._retry_at:
            return None
        self._discard_to = None
        try:
            result = super().step()
        except NoDiscardBin as why:
            return self._hold(piece, str(why))
        if self._phase == "init" and result is None:
            return None  # still waiting for the flaps or the chute
        self._held = self._quiet_until = None
        self._retry_at = 0.0
        if self._discard_to is None or result is not DistributionState.READY:
            return result
        return self._aim(self._discard_to)

    def _openAllDoorsForPassthrough(self) -> None:
        if not self._discard_on:
            super()._openAllDoorsForPassthrough()
            return
        # Before the engine writes anything about the piece, so a held piece
        # is simply looked at again.
        address = find(self.layout, self.chute, self._isLayerUsable)
        piece = self._waiting_piece()
        if not self._discard_oversize and (
            piece.too_big or self._exceedsLayerMaxDimension(piece, address.layer_index)
        ):
            raise NoDiscardBin("This piece is too big for the discard bin.")
        if not self._selectDoor(address.layer_index):
            raise NoDiscardBin("The flap of the discard bin's layer does not work.")
        self._discard_to = address

    def _aim(self, address: Any) -> None:
        piece = self._piece
        piece.destination_bin = (address.layer_index, address.section_index, address.bin_index)
        piece.updated_at = time.time()
        self.event_queue.put(knownObjectToEvent(piece))
        self.logger.info(f"Positioning: piece {piece.uuid} goes to the discard bin {piece.destination_bin}")
        if not self.gc.disable_servos:
            self._door_servo_index = address.layer_index
        self._target_address = address
        if self.chute.positionCheckDue():
            self._startPositionCheck()
            return
        self._startChuteMove()
        self._moving_started_at = time.monotonic()

    def _hold(self, piece: Any, reason: str) -> DistributionState | None:
        now = time.monotonic()
        self._retry_at = now + RETRY_S
        uuid = piece.uuid if piece is not None else ""
        if self._held != uuid:
            self._held, self._quiet_until = uuid, None
        elif self._quiet_until is None:
            # The machine stands still during an incident, so it was closed.
            self._quiet_until = now + QUIET_S
        if self._quiet_until is not None:
            if now < self._quiet_until:
                return None
            self._quiet_until = None
        self.logger.warning(f"Positioning: holding piece {uuid}: {reason}")
        if not incidents.report(self.gc, INCIDENT, subject="Distribution", reason=reason, piece_uuid=uuid):
            self._held = None  # another incident was first: ask again after it
        return None
