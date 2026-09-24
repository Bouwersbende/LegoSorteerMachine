"""C4 rotation priority (two_piece.py): draining the forward zone (precise +
exit-approach + the gap) must happen ONE PIECE AT A TIME, fully, before a new
drop-zone piece is ever staged forward. Eject and stage used to run
back-to-back as a single continuous rotation whenever a drop piece was ready
— which meant a piece already sitting in precise could get dragged along by
a motor move only sized to converge some OTHER (older) head onto the
fall-off. See TwoPieceClassificationChannel._maybeStartRotation / _ejecting.
"""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from typing import Optional

from defs.known_object import PieceStage
from subsystems.classification_channel.simple_state_machine_rev01.rev01_config import (
    Rev01Config,
)
from subsystems.classification_channel.two_piece import (
    _ZONE_DROP,
    _Phase,
    _TrackedPiece,
    TwoPieceClassificationChannel,
)


class FakeWorker:
    def __init__(self) -> None:
        self.ctx = SimpleNamespace(known_object=None)


def _mkChannel(config: Optional[Rev01Config] = None) -> TwoPieceClassificationChannel:
    ch = TwoPieceClassificationChannel.__new__(TwoPieceClassificationChannel)
    ch.logger = logging.getLogger("test_c4_rotation_priority")
    ch.ctx = SimpleNamespace(config=config or Rev01Config())
    ch.shared = SimpleNamespace(distribution_ready=True)
    ch._pieces = {}
    ch._phase = _Phase.WAITING
    ch._eject_target = None
    ch._stage_target = None
    ch._phase_started_at = time.monotonic()
    return ch


def _mkPiece(
    channel: TwoPieceClassificationChannel,
    track_id: int,
    zone: int,
    *,
    gap_to_exit: float,
    ready: bool = False,
    now: Optional[float] = None,
) -> _TrackedPiece:
    now = now if now is not None else time.monotonic()
    tp = _TrackedPiece(track_id, FakeWorker(), now)
    tp.zone = zone
    tp.gap_to_exit = gap_to_exit
    tp.last_seen = now
    if ready:
        tp.capture_done = True
        tp.result_applied = True
        tp.placed = True
        tp.worker.ctx.known_object = SimpleNamespace(stage=PieceStage.distributing)
    channel._pieces[track_id] = tp
    return tp


class TestForwardZoneDrainsBeforeStaging:
    def test_ready_head_alone_ejects_without_touching_stage_target(self) -> None:
        ch = _mkChannel()
        head = _mkPiece(ch, 1, zone=0, gap_to_exit=10.0, ready=True)  # zone NONE: forward

        ch._maybeStartRotation()

        assert ch._phase == _Phase.EJECTING
        assert ch._eject_target is head
        assert ch._stage_target is None  # never bundled with a stage

    def test_ready_head_ejects_even_with_a_drop_piece_waiting(self) -> None:
        # This is the exact bug: previously, a captured drop piece bundled
        # into the SAME rotation as the head's eject. Now it must not.
        ch = _mkChannel()
        head = _mkPiece(ch, 1, zone=0, gap_to_exit=10.0, ready=True)
        drop_piece = _mkPiece(ch, 2, zone=_ZONE_DROP, gap_to_exit=200.0)
        drop_piece.capture_done = True

        ch._maybeStartRotation()

        assert ch._phase == _Phase.EJECTING
        assert ch._eject_target is head
        assert ch._stage_target is None

    def test_not_ready_head_blocks_staging_even_with_a_captured_drop_piece(self) -> None:
        ch = _mkChannel()
        _mkPiece(ch, 1, zone=0, gap_to_exit=10.0, ready=False)  # still classifying
        drop_piece = _mkPiece(ch, 2, zone=_ZONE_DROP, gap_to_exit=200.0)
        drop_piece.capture_done = True

        ch._maybeStartRotation()

        assert ch._phase == _Phase.WAITING  # unchanged — just waits
        assert ch._eject_target is None
        assert ch._stage_target is None

    def test_second_forward_piece_still_blocks_staging_after_head_would_eject(self) -> None:
        # Two pieces sitting forward (e.g. from an earlier clump): only the
        # frontmost (head) is targeted, but the trailing one's mere presence
        # must keep staging blocked — draining is strictly one at a time.
        ch = _mkChannel()
        head = _mkPiece(ch, 1, zone=0, gap_to_exit=10.0, ready=True)
        _mkPiece(ch, 2, zone=0, gap_to_exit=60.0, ready=False)
        drop_piece = _mkPiece(ch, 3, zone=_ZONE_DROP, gap_to_exit=200.0)
        drop_piece.capture_done = True

        ch._maybeStartRotation()

        assert ch._phase == _Phase.EJECTING
        assert ch._eject_target is head
        assert ch._stage_target is None

    def test_stages_once_forward_zone_is_fully_empty(self) -> None:
        ch = _mkChannel()
        drop_piece = _mkPiece(ch, 1, zone=_ZONE_DROP, gap_to_exit=200.0)
        drop_piece.capture_done = True

        ch._maybeStartRotation()

        assert ch._phase == _Phase.STAGING
        assert ch._stage_target is drop_piece
        assert ch._eject_target is None

    def test_does_not_stage_an_uncaptured_drop_piece_even_with_forward_empty(self) -> None:
        ch = _mkChannel()
        _mkPiece(ch, 1, zone=_ZONE_DROP, gap_to_exit=200.0)  # capture_done=False

        ch._maybeStartRotation()

        assert ch._phase == _Phase.WAITING
        assert ch._stage_target is None


class TestEjectReturnsToWaitingNotStaging:
    def test_ejecting_with_no_target_goes_to_waiting(self) -> None:
        ch = _mkChannel()
        ch._eject_target = None
        ch._phase = _Phase.EJECTING

        ch._ejecting(SimpleNamespace(exit_com_forward_to_center_deg=None), stopped=True, now=time.monotonic())

        assert ch._phase == _Phase.WAITING

    def test_ejecting_completion_goes_to_waiting_not_staging(self) -> None:
        ch = _mkChannel()
        now = time.monotonic()
        target = _mkPiece(ch, 1, zone=0, gap_to_exit=0.0, now=now)
        target.last_seen = now - 1.0  # long gone -> confirmed ejected
        ch._eject_target = target
        ch._stage_target = _mkPiece(ch, 2, zone=_ZONE_DROP, gap_to_exit=200.0, now=now)
        ch.transport = SimpleNamespace(advanceTransport=lambda: None)

        ch._ejecting(SimpleNamespace(exit_com_forward_to_center_deg=0.0), stopped=True, now=now)

        assert ch._phase == _Phase.WAITING
        assert ch._eject_target is None
        # _maybeStartRotation (called on the next WAITING tick) is what
        # re-decides whether to drain further or stage — _ejecting itself
        # must not pre-empt that by jumping straight to STAGING.
