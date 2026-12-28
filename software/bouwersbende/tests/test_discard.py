"""Rejected pieces go to the discard bin, or stay on the channel."""

from __future__ import annotations

import queue
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import incidents
from bouwersbende import connect
from bouwersbende.discard import positioning as ours
from bouwersbende.discard import settings, startup, sweep
from defs.known_object import ClassificationStatus, KnownObject, PieceStage
from hardware.fault import HardwareFault
from irl.bin_layout import Bin, BinSection, BinSize, DistributionLayout, Layer
from subsystems.distribution.states import DistributionState

FIXED_FLAP = "[servo]\nfixed_closed_single_layer = true\n"
WITH_FLAPS = "[discard]\nenabled = true\n"


class Stats:
    def __init__(self):
        self.incident = None

    def activeIncident(self):
        return self.incident

    def setActiveIncident(self, incident):
        self.incident = incident

    def clearActiveIncident(self, *, kind=None, resolved_by="system"):
        self.incident = None

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class Servo:
    available = is_calibrated = stopped = True

    def __init__(self):
        self.moves = []

    def open(self):
        self.moves.append("open")
        return True

    def close(self):
        self.moves.append("closed")
        return True


class Machine:
    """Two bins per layer; the second bin of the first layer is the discard bin."""

    def __init__(self, layers=1, servos=0):
        self.layout = DistributionLayout([
            Layer([BinSection([Bin(BinSize.BIG, [f"bag{i}"]), Bin(BinSize.BIG)])]) for i in range(layers)
        ])
        self.layout.layers[0].sections[0].bins[1].category_ids = ["misc"]
        self.chute = MagicMock(checking=False, homed=True)
        self.chute.positionCheckDue.return_value = False
        self.chute.moveToBin.return_value = 100
        self.chute.stepper.stopped = True
        self.irl = SimpleNamespace(
            servos=[Servo() for _ in range(servos)], chute=self.chute, distribution_layout=self.layout)
        self.gc = SimpleNamespace(
            logger=MagicMock(), runtime_stats=Stats(), disable_servos=servos == 0, disable_chute=False)
        self.piece = KnownObject()
        self.piece.classification_status = ClassificationStatus.not_found
        self.shared = MagicMock(bucket_passthrough_hold=False)
        self.shared.transport.getPieceForDistributionPositioning.side_effect = lambda: self.piece
        self.profile = MagicMock()
        self.profile.highValueCategoryId.return_value = None
        self.state = connect.positioning_class()(
            self.irl, self.gc, self.shared, self.chute, self.layout, self.profile, queue.Queue())

    @property
    def aimed_at(self):
        if not self.chute.moveToBin.called:
            return None
        to = self.chute.moveToBin.call_args.args[0]
        return to.layer_index, to.section_index, to.bin_index


@pytest.fixture
def machine(own_data, monkeypatch):
    import bin_contents

    monkeypatch.setattr(bin_contents, "get_current_bin_piece_counts", lambda: {})

    def make(text, **kwargs):
        (own_data / "machine.toml").write_text(text)
        return Machine(**kwargs)

    return make


def held(m) -> bool:
    return m.piece.stage != PieceStage.distributing and m.aimed_at is None


def test_off_is_basicallys_bucket(machine):
    m = machine("", servos=1)
    assert m.state.step() is DistributionState.READY
    assert m.irl.servos[0].moves == ["open"]
    assert m.piece.destination_bin is None and m.aimed_at is None


def test_a_rejected_piece_waits_for_the_chute_and_goes_to_the_discard_bin(machine):
    m = machine(FIXED_FLAP)
    m.chute.stepper.stopped = False
    assert m.state.step() is None
    assert m.aimed_at == (0, 0, 1) and m.piece.destination_bin == (0, 0, 1)
    assert m.state.step() is None  # not released while the chute still turns
    m.chute.stepper.stopped = True
    assert m.state.step() is DistributionState.READY


def test_flaps_above_open_and_the_discard_flap_closes(machine):
    m = machine(WITH_FLAPS, layers=2, servos=2)
    layers = m.layout.layers
    layers[0].sections[0].bins[1].category_ids = []
    layers[1].sections[0].bins[1].category_ids = ["misc"]
    assert m.state.step() is None
    assert m.aimed_at == (1, 0, 1)
    assert [servo.moves for servo in m.irl.servos] == [["open"], ["closed"]]


def test_a_piece_of_a_set_still_goes_to_its_bag(machine):
    m = machine(FIXED_FLAP)
    m.piece.part_id, m.piece.color_id = "3001", "5"
    m.profile.getCategoryIdForPart.return_value = "bag0"
    m.state.step()
    assert m.aimed_at == (0, 0, 0)


@pytest.mark.parametrize("loose", [True, False])
def test_other_pieces_that_basically_drops_go_to_the_discard_bin(machine, loose):
    m = machine(FIXED_FLAP)
    m.piece.part_id, m.piece.color_id = "3001", "5"
    m.profile.getCategoryIdForPart.return_value = "bag0" if loose else "no-bin"
    m.shared.bucket_passthrough_hold = loose
    m.state.step()
    assert m.aimed_at == (0, 0, 1)


@pytest.mark.parametrize("break_it", ["none", "full", "unreachable", "off"])
def test_without_a_usable_discard_bin_the_piece_is_held(machine, monkeypatch, break_it):
    import bin_contents

    m = machine(FIXED_FLAP)
    layer = m.layout.layers[0]
    if break_it == "none":
        layer.sections[0].bins[1].category_ids = ["overig"]
    elif break_it == "full":
        layer.max_pieces_per_bin = 5
        monkeypatch.setattr(bin_contents, "get_current_bin_piece_counts", lambda: {(0, 0, 1): 5})
    elif break_it == "unreachable":
        m.chute.isBinReachable.return_value = False
    else:
        layer.sections[0].enabled = False
    assert m.state.step() is None
    assert held(m)
    card = incidents.describe(m.gc.runtime_stats.incident)
    assert card["title"] == "A rejected piece has nowhere to go"
    assert [a["label"] for a in card["actions"]] == ["Done"]


def test_a_piece_too_big_is_held_unless_the_bin_takes_it(machine):
    m = machine(FIXED_FLAP)
    m.piece.too_big = True
    m.state.step()
    assert held(m)
    m = machine(FIXED_FLAP + "[discard]\naccept_oversize = true\n")
    m.piece.too_big = True
    m.state.step()
    assert m.aimed_at == (0, 0, 1)


def test_done_gives_time_to_see_the_piece_is_gone_and_then_asks_again(machine, monkeypatch):
    m = machine(FIXED_FLAP)
    now = [100.0]
    monkeypatch.setattr(ours, "time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))
    bin_ = m.layout.layers[0].sections[0].bins[1]
    bin_.category_ids = ["overig"]
    m.state.step()
    m.gc.runtime_stats.incident = None  # Done
    for _ in range(4):
        now[0] += 2
        assert m.state.step() is None
        assert m.gc.runtime_stats.incident is None
    now[0] += 5
    m.state.step()
    assert m.gc.runtime_stats.incident is not None

    m.gc.runtime_stats.incident = None
    now[0] += 2
    piece, m.piece = m.piece, None  # taken off
    assert m.state.step() is DistributionState.IDLE
    m.piece = piece
    bin_.category_ids = ["misc"]
    m.state.step()
    assert m.aimed_at == (0, 0, 1)


def test_a_fixed_flap_cannot_go_without(own_data):
    with pytest.raises(ValueError, match="needs the discard bin"):
        settings.enabled({"servo": {"fixed_closed_single_layer": True}, "discard": {"enabled": False}})
    assert settings.enabled({}) is False


def test_start_up_checks_the_layout_and_homes_the_chute_first(machine):
    m = machine(FIXED_FLAP)
    startup.before_first_movement(m.gc, m.irl)
    m.chute.home.assert_called_once()
    m.chute.home.return_value = False
    with pytest.raises(HardwareFault):
        startup.before_first_movement(m.gc, m.irl)
    m = machine(FIXED_FLAP, layers=2)
    with pytest.raises(HardwareFault, match="only layer 1"):
        startup.before_first_movement(m.gc, m.irl)
    m = machine("", servos=1)
    startup.before_first_movement(m.gc, m.irl)
    m.chute.home.assert_not_called()


def test_the_channel_only_turns_empty_with_the_chute_at_the_discard_bin(machine, monkeypatch):
    from subsystems.classification_channel.two_piece import channel_clear

    m = machine(FIXED_FLAP)
    turned = []
    m.irl.carousel_stepper = MagicMock()
    m.gc.perception_service = SimpleNamespace(
        read_state=lambda _channel: SimpleNamespace(n_pieces=0 if turned else 1))
    monkeypatch.setattr(channel_clear, "_carouselStepper", lambda irl: MagicMock())
    monkeypatch.setattr(channel_clear, "_advanceOneStep", lambda *a: turned.append(1) or True)
    monkeypatch.setattr(channel_clear.C4FiveSectorPlatter, "from_irl_config", lambda config: MagicMock())
    m.chute.moveToAngleBlocking.return_value = None  # it does not get there
    with pytest.raises(HardwareFault):
        channel_clear.clearChannelByAdvancing(m.gc, m.irl, None)
    assert not turned
    m.chute.moveToAngleBlocking.return_value = 100
    assert channel_clear.clearChannelByAdvancing(m.gc, m.irl, None).cleared
    assert m.chute.getAngleForBin.call_args.args[0].bin_index == 1


def test_a_stuck_channel_without_a_discard_bin_waits_for_the_operator(machine, monkeypatch):
    m = machine(FIXED_FLAP)
    m.layout.layers[0].sections[0].bins[1].category_ids = []
    channel = sweep.DiscardClassificationChannel.__new__(sweep.DiscardClassificationChannel)
    channel.gc, channel.irl, channel.logger = m.gc, m.irl, m.gc.logger
    engine = MagicMock()
    monkeypatch.setattr(sweep.TwoPieceClassificationChannel, "attemptStallAutoClear", engine)
    assert channel.attemptStallAutoClear(max_output_deg=720).cleared is False
    engine.assert_not_called()
    m.layout.layers[0].sections[0].bins[1].category_ids = ["misc"]
    channel.attemptStallAutoClear(max_output_deg=720)
    engine.assert_called_once()


def test_choosing_the_discard_bin_on_the_page(own_data, monkeypatch):
    from fastapi.testclient import TestClient

    import server.api as api
    import server.shared_state as shared_state
    from server.routers import bins

    client = TestClient(api.app)
    monkeypatch.setattr(shared_state, "controller_ref", object())
    saved = [[[["misc"], ["bag1"]]]]
    monkeypatch.setattr(bins, "_current_bin_categories", lambda: [[[list(b) for b in s] for s in la] for la in saved])
    monkeypatch.setattr(bins, "_apply_and_persist_bin_categories", lambda new: saved.__setitem__(slice(None), new))
    url, second = "/api/bouwersbende/discard", {"layer_index": 0, "section_index": 0, "bin_index": 1}
    assert client.get(url).json()["enabled"] is False
    assert client.post(url, json=second).status_code == 409
    (own_data / "machine.toml").write_text(FIXED_FLAP)
    answer = client.post(url, json=second)
    assert answer.status_code == 200, answer.text
    assert saved == [[[[], ["bag1", "misc"]]]]
    assert client.post(url, json=second | {"bin_index": 9}).status_code == 404
