import json
import os
import time
from enum import Enum
from typing import Optional

from defs.known_object import (
    ClassificationStatus,
    KnownObject,
    PieceStage,
    RecognitionImage,
)

from . import crop_quality
from .simple_state_machine_rev01.base import Rev01BaseState
from .simple_state_machine_rev01.channel_clear import (
    ChannelClearResult,
    clearChannelByAdvancing,
)
from .simple_state_machine_rev01.constants import C4_TRAVEL_SIGN
from .simple_state_machine_rev01.context import SimpleStateMachineRev01Context

LOG_TAG = "[C4-2PIECE]"

# perception.arcs._region_lookup / PieceObservation.zone_code values. The
# classification channel is a rotating platter viewed from above; pieces travel
# FORWARD (one way, never reversed) through these zones in this order:
#   DROP  -> PRECISE (the holding region) -> EXIT (the fall-off)
# Anything that has LEFT the drop zone (PRECISE, EXIT, or the unnamed gap NONE
# between them) is "forward" and part of the processing queue.
_ZONE_NONE = 0
_ZONE_DROP = 1
# (2 = exit / the fall-off, 3 = precise / the holding region; we only branch on
# DROP vs not-DROP — "left the drop zone" is what matters for the queue.)

# Identity is the source of truth (PieceObservation.sv_bt_track_id). A track id
# that has been missing from perception for longer than this is treated as gone
# (the piece left the channel). Long enough to ride out a detector blink, short
# enough to react within a cycle.
_TRACK_GONE_RETIRE_S = 0.7
# The ejecting piece is "ejected" the instant its track id stays gone this long.
# Slightly under the retire window so we commit the discharge before the bookkeep
# prune runs. This is the user's rule: "if that ID has disappeared, the piece has
# been ejected."
_EJECT_GONE_CONFIRM_S = 0.35
# A forward (already left the drop zone) piece that was NEVER captured/classified
# — a stray, a detector-churn leftover, or the trailing piece of a multi-drop
# that skipped the drop zone — is routed to misc after this long so it can be
# ejected instead of deadlocking as an un-shippable head.
_STRAY_MISC_S = 4.0
# Fixed forward nudge (output deg) used while STAGING once the leading piece has
# already reached/passed precise but the drop zone still isn't clear — keeps
# pushing the clump out of the drop zone without a gap to size against.
_STAGE_STEP_DEG = 25.0

# Als er meerdere stukjes tegelijk in de wachtrij staan (multi-drop-situatie),
# ejecten/stagen we bewust langzamer dan normaal, in hele kleine stapjes —
# GEEN vooraf-berekende "veilige afstand" (bleek te star: werkte alleen bij
# >=40 graden tussenruimte). In plaats daarvan: elke stap is klein en vast,
# en elke volgende tick beslist opnieuw, met verse gap_to_exit-waarden voor
# ALLE stukjes (via de normale _observe()-cyclus), hoe de volgende stap eruit
# ziet — nooit een afstand "onthouden" voor meerdere stappen vooruit.
_MULTI_PIECE_SPEED_FACTOR = 0.69  # 10% van de normale snelheid
_MULTI_DRAIN_STEP_DEG = 3.0       # kleine, vaste stap tijdens multi-drain

_CLASSIFY_MAX_RETRIES = 2

# Hoe dicht (in graden, gap_to_exit-verschil) het voorste stukje bij het
# eerstvolgende stukje moet liggen om als "multi-drop" te gelden — ELKE
# tick opnieuw berekend met verse gap_to_exit-waarden, geen eenmalige/
# vastzittende vlag. Puur gebaseerd op AANTAL stukjes (zoals hiervoor) zou
# ook 2 stukjes ver-uit-elkaar op het kanaal als "multi-drop" behandelen,
# wat onnodig traag/voorzichtig is voor een volkomen normale situatie.
_MULTI_DROP_PROXIMITY_DEG = 30.0

# Safety ceilings so a move that never resolves can't wedge the machine forever.
_EJECT_TIMEOUT_S = 15.0
_STAGE_TIMEOUT_S = 15.0

# Stall-watchdog progress signal: a tracked piece's gap-to-exit must change by
# more than this (output deg) to count as the piece actually moving. Well above
# per-frame detection jitter on a stationary piece, well below any real nudge.
_PROGRESS_MOVE_DEG = 5.0


class _Phase(Enum):
    # Platter STOPPED. Observe, photograph the drop-zone piece, classify, and aim
    # the chute for the head piece. The only place we accept a new piece.
    WAITING = "waiting"
    # Rotating the head piece off the fall-off. Done when its track id is gone.
    EJECTING = "ejecting"
    # Rotating the clump forward until the drop zone is clear (the new piece, plus
    # any multi-drop siblings, have all left the drop zone).
    STAGING = "staging"


class _TrackedPiece:
    """One physical piece on the channel, keyed by its perception track id. Owns
    a private capture/classify worker (its own KnownObject + burst context) so two
    pieces never share classification state."""

    def __init__(self, track_id: int, worker: Rev01BaseState, now: float) -> None:
        self.track_id = track_id
        self.worker = worker
        self.zone = _ZONE_NONE
        self.bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
        self.gap_to_exit: Optional[float] = None
        # Gap at the last time this piece was credited with real movement (the
        # stall watchdog's "has it moved substantially" reference point).
        self.progress_gap: Optional[float] = None
        self.created_at = now
        self.last_seen = now
        # Burst capture (drop zone only) has finished -> safe to rotate the piece
        # out of the drop zone.
        self.capture_done = False
        # Classification result has been written onto the KnownObject.
        self.result_applied = False
        # Handed to distribution (chute is aiming / aimed for it).
        self.placed = False
        # Two+ pieces landed in the drop zone at once -> can't classify reliably,
        # route to the misc bin. multi_drop_group ties the clump's distinct track
        # ids together as one logical multi-drop (None when not a multi-drop).
        self.double_feed = False
        self.multi_drop_group: Optional[int] = None
        self.classify_retries = 0
        self.is_merged_multi = False

    @property
    def known_object(self) -> Optional[KnownObject]:
        return self.worker.ctx.known_object


class TwoPieceClassificationChannel(Rev01BaseState):
    """Hold up to two pieces on the classification channel, one cycle ahead of
    the chute: a HEAD being classified + aimed + ejected, and a fresh piece
    captured in the drop zone. The platter only ever turns FORWARD (clockwise);
    no move is reversed.

    SOURCE OF TRUTH = perception track ids (``PieceObservation.sv_bt_track_id``):
    a piece's id leaving the drop zone confirms it staged; a piece's id
    DISAPPEARING confirms it was ejected off the fall-off.

    The channel is treated as an ORDERED QUEUE (most-forward = head), not a fixed
    "one in precise, one in drop" pair — so a multi-drop clump or a stray that
    lands between zones is always part of the queue and never stranded.

    State machine (platter-level; per-piece classification runs concurrently):

      WAITING (stopped) --------------------------------------------------+
        - photograph the drop piece (drop zone only), classify off-thread |
        - aim the chute for the head once it's classified                 |
        - feeder may add a piece only here (drop clear + stopped)         |
        - ROTATE, PRIORITY ORDER (never both at once — see below):        |
            1. forward zone occupied + head ready  -> EJECTING            |
            2. forward zone EMPTY + drop piece captured -> STAGING        |
            (forward occupied but head not ready yet -> wait)             |
                                                                          |
      EJECTING (moving) -- push the head off the fall-off                 |
        - done when its track id is gone -> commit it to distribution     |
          -> WAITING (re-checks the forward zone from scratch — a second  |
             or third forward piece gets drained the same way, one at a   |
             time, before anything new is ever staged)                    |
                                                                          |
      STAGING (moving) -- only ever entered with the forward zone         |
        confirmed empty. Advance until the DROP ZONE IS CLEAR (whole      |
        clump leaves drop) -> WAITING ------------------------------------+

    Ejecting and staging deliberately never share one rotation: a piece
    already sitting in precise must never get dragged along by a motor move
    that was only sized to converge some OTHER (older) head onto the
    fall-off. Each eject is its own stop-start cycle; a new piece only enters
    precise once nothing is left ahead of it. ``_maxSafeMove`` is the
    additional per-move guard: even a single eject/stage move is capped so it
    can never push a DIFFERENT already-waiting piece past its own safety
    margin around the exit zone.

    "Ready" for the head = classified AND the distribution chute is aimed for it.
    A multi-drop's pieces stay distinct but share a ``multi_drop_group`` id and
    all route to misc, draining one per cycle — each still gets its own eject.

    The single-piece SIMPLE_STATE_MACHINE_REV01 path is untouched.
    """

    def __init__(
        self,
        irl,
        irl_config,
        gc,
        shared,
        transport,
        vision,
        event_queue,
        context: SimpleStateMachineRev01Context,
    ):
        super().__init__(
            irl, irl_config, gc, shared, transport, vision, event_queue, context
        )
        self._deps = (irl, irl_config, gc, shared, transport, vision, event_queue)
        self._pieces: dict[int, _TrackedPiece] = {}
        self._phase = _Phase.WAITING
        self._eject_target: Optional[_TrackedPiece] = None
        self._stage_target: Optional[_TrackedPiece] = None
        self._phase_started_at = 0.0
        # Stall-watchdog progress signal (read by ClassificationChannelStateMachine):
        # last time the flow demonstrably moved forward — a real piece leaving
        # the channel, substantial piece movement, or a capture/classify/place
        # milestone. Deliberately NOT credited: phase changes (timeout ping-pong),
        # new track ids appearing, churn tracks retiring, and motor moves whose
        # piece never moved — those are exactly the wedges the watchdog must catch.
        self.last_progress_at = time.monotonic()
        # Multi-feed debounce: consecutive distinct frames showing >1 drop-zone id.
        self._multi_drop_streak = 0
        self._multi_drop_last_ts = -1.0
        # Monotonic counter for multi_drop_group ids; advanced once per new clump.
        self._multi_drop_seq = 0
        self.ctx.reset()
        self.ctx.known_object = None

    # ------------------------------------------------------------- watchdog API

    def noteProgress(self) -> None:
        self.last_progress_at = time.monotonic()

    def phaseName(self) -> str:
        return self._phase.value

    def _aimChuteAtMiscBeforeClear(self) -> None:
        """GEPATCHT: vlak vóór een geforceerde stall-clear-rotatie, richt de
        chute EERST expliciet op het bakje dat 'overig' of 'misc' toegewezen
        heeft gekregen — zodat stukjes die tijdens deze noodgreep vallen
        (waar geen normale, per-stukje bakje-toewijzing gebeurt) in overig/
        misc terechtkomen i.p.v. in een willekeurig, ander echt bakje.
        Hergebruikt de ENIGE, al-bestaande Chute-instantie (irl.chute) —
        maakt GEEN eigen, aparte Chute aan (dat zou de positie-tracking uit
        sync kunnen laten lopen met het echte, lopende systeem)."""
        try:
            from irl.bin_layout import getBinLayout, mkLayoutFromConfig, applyCategories
            from subsystems.distribution.chute import BinAddress
            from local_state import get_bin_categories

            chute = getattr(self.irl, "chute", None)
            if chute is None:
                return
            # GEPATCHT: 3 stappen nodig om de ECHTE, live categorie-
            # toewijzingen te krijgen — getBinLayout() geeft alleen
            # bakje-GROOTTES (small/medium/big), mkLayoutFromConfig() bouwt
            # daar een lege DistributionLayout van, en pas applyCategories()
            # (met de apart-opgeslagen get_bin_categories()) vult de echte
            # .category_ids per bakje in — exact dezelfde stappen die
            # Positioning zelf ook gebruikt.
            layout = mkLayoutFromConfig(getBinLayout())
            opgeslagen_categorieen = get_bin_categories()
            if opgeslagen_categorieen is not None:
                applyCategories(layout, opgeslagen_categorieen)
            # GEPATCHT: gebruik het ACTIEVE profiel's eigen default_category_id
            # i.p.v. de vaste tekst "overig" — zodat dit werkt ongeacht welke
            # naam jij zelf kiest voor je restcategorie in een profiel-JSON.
            # "misc" blijft ALTIJD meegenomen, want dat is basically's eigen,
            # systeem-vaste constante (MISC_CATEGORY), los van je profielkeuze.
            doel_categorieen = {"misc"}
            profiel_pad = getattr(self.gc, "sorting_profile_path", None)
            if profiel_pad and os.path.exists(profiel_pad):
                try:
                    with open(profiel_pad) as f:
                        profiel = json.load(f)
                    default_cat = profiel.get("default_category_id")
                    if default_cat:
                        doel_categorieen.add(str(default_cat))
                except Exception:
                    pass
            for layer_idx, layer in enumerate(layout.layers):
                for section_idx, section in enumerate(layer.sections):
                    for bin_idx, b in enumerate(section.bins):
                        if doel_categorieen & set(b.category_ids):
                            address = BinAddress(
                                layer_index=layer_idx,
                                section_index=section_idx,
                                bin_index=bin_idx,
                            )
                            chute.moveToBin(address)
                            self.logger.warning(
                                f"{LOG_TAG} stall auto-clear: chute vooraf naar "
                                f"overig/misc-bakje gericht (layer={layer_idx}, "
                                f"section={section_idx}, bin={bin_idx})"
                            )
                            return
            self.logger.warning(
                f"{LOG_TAG} stall auto-clear: geen bakje met overig/misc "
                f"gevonden — chute NIET vooraf gericht, stukjes kunnen in een "
                f"willekeurig bakje vallen"
            )
        except Exception as exc:
            self.logger.warning(
                f"{LOG_TAG} stall auto-clear: kon chute niet vooraf op "
                f"overig/misc richten: {exc}"
            )

    def attemptStallAutoClear(self, *, max_output_deg: float) -> ChannelClearResult:
        """Forced recovery for a wedged channel: rotate forward (occupancy-checked,
        blocking) until perception sees the channel empty or the budget runs out.
        A placed head is committed to distribution first — the chute is already
        aimed for it, so the forced rotation drops it exactly where the normal
        eject would have. Everything else on the channel falls wherever the chute
        happens to point; their in-flight objects are abandoned."""
        placed = next((tp for tp in self._pieces.values() if tp.placed), None)
        if placed is not None:
            obj = placed.known_object
            if obj is not None and obj.stage == PieceStage.distributing:
                self.transport.advanceTransport()
                self.logger.info(
                    f"{LOG_TAG} stall auto-clear: committed placed head "
                    f"track={placed.track_id} to distribution"
                )
        # GEPATCHT: richt de chute EERST op overig/misc, vóórdat de
        # geforceerde rotatie begint — zie _aimChuteAtMiscBeforeClear().
        self._aimChuteAtMiscBeforeClear()
        result = clearChannelByAdvancing(
            self.gc,
            self.irl,
            self.irl_config,
            vision=self.cv._vision,
            max_output_deg=max_output_deg,
            label=LOG_TAG,
        )
        if result.cleared:
            for tp in self._pieces.values():
                try:
                    tp.worker.abandonInFlightObject(
                        "stall auto-clear forced the piece off the channel"
                    )
                except Exception:
                    pass
            self._pieces = {}
            self._eject_target = None
            self._stage_target = None
            self._multi_drop_streak = 0
            self._multi_drop_last_ts = -1.0
            self._enterPhase(_Phase.WAITING)
        return result

    # ------------------------------------------------------------------ main

    def step(self) -> None:
        perception_service = getattr(self.gc, "perception_service", None)
        if perception_service is None:
            return
        state = perception_service.read_state(4)
        stepper = getattr(self.irl, "carousel_stepper", None)
        stopped = bool(getattr(stepper, "stopped", True))
        now = time.monotonic()

        self._observe(state, now)

        # The classification channel OWNS the feeder admission gate. Ready only
        # when we are idle between cycles (not mid-rotation) AND the drop zone is
        # clear AND the platter has settled — i.e. "rotation complete, drop empty".
        ready = self._phase == _Phase.WAITING and (not state.in_drop) and stopped
        self.setClassificationReady(ready, "waiting + drop clear + stopped")

        # Classification results arrive on background threads — apply them every
        # tick regardless of phase.
        self._applyResults(perception_service, now)

        if self._phase == _Phase.WAITING:
            if stopped:
                self._captureDropPieces(perception_service, now)
                self._aimChuteForHead(perception_service, now)
                self._maybeStartRotation()
        elif self._phase == _Phase.EJECTING:
            self._ejecting(state, stopped, now)
        elif self._phase == _Phase.STAGING:
            self._staging(state, stopped, now)

    # ------------------------------------------------- perception reconciliation

    def _observe(self, state, now: float) -> None:
        """Match this frame's observations to tracked pieces by track id, create
        pieces for new ids, retire pieces whose id has been gone too long, and
        flag double feeds."""
        for po in getattr(state, "pieces", ()):
            tid = po.sv_bt_track_id
            if tid is None:
                continue  # untracked box — counts for zone occupancy, not identity
            tp = self._pieces.get(tid)
            if tp is None:
                tp = self._createPiece(tid, now)
            tp.zone = int(po.zone_code)
            b = po.bbox
            tp.bbox = (int(b[0]), int(b[1]), int(b[2]), int(b[3]))
            tp.gap_to_exit = po.com_forward_to_exit_deg
            tp.last_seen = now
            if po.is_merged_multi:
                tp.is_merged_multi = True
            # Watchdog progress: the piece physically moved a substantial amount.
            if tp.gap_to_exit is not None:
                gap = float(tp.gap_to_exit)
                if tp.progress_gap is None:
                    tp.progress_gap = gap
                elif abs(gap - tp.progress_gap) > _PROGRESS_MOVE_DEG:
                    tp.progress_gap = gap
                    self.noteProgress()

        self._retireGonePieces(now)
        self._flagDoubleFeeds(state)

    def _createPiece(self, track_id: int, now: float) -> _TrackedPiece:
        # Track the id for position immediately, but DEFER the KnownObject: it's
        # created only when the piece is actually photographed (a real drop
        # arrival) or routed to distribution (see _ensureKnownObject). A transient
        # detection that appears mid-channel and does neither is tracked but never
        # becomes a UI 'piece' — no spam of pending objects, no false multi-drop.
        worker = Rev01BaseState(*self._deps, SimpleStateMachineRev01Context())
        worker.ctx.reset()
        worker.ctx.known_object = None
        tp = _TrackedPiece(track_id, worker, now)
        self._pieces[track_id] = tp
        return tp

    def _ensureKnownObject(self, tp: _TrackedPiece) -> None:
        if tp.worker.ctx.known_object is not None:
            return
        tp.worker.ctx.known_object = KnownObject(
            stage=PieceStage.created,
            classification_status=ClassificationStatus.pending,
            first_carousel_seen_ts=time.time(),
        )
        tp.worker.emitKnownObject()
        self.logger.info(f"{LOG_TAG} new piece track={tp.track_id}")

    def _retireGonePieces(self, now: float) -> None:
        for tid in [
            tid
            for tid, tp in self._pieces.items()
            if (now - tp.last_seen) > _TRACK_GONE_RETIRE_S
        ]:
            tp = self._pieces.pop(tid)
            # A piece already handed to distribution has a terminal status, so
            # abandonInFlightObject is a no-op for it. Only an in-flight piece
            # (photographed but never classified/distributed) is dropped from the
            # UI — e.g. a stray that fell off before it could be processed.
            tp.worker.abandonInFlightObject("track id gone (left channel)")
            # Watchdog progress: a REAL piece (one that became a UI object) left
            # the channel. Churn tracks (no KnownObject) get no credit, so id
            # flapping can't mask a wedge.
            if tp.known_object is not None:
                self.noteProgress()
            self.logger.info(f"{LOG_TAG} retired piece track={tid}")

    def _flagDoubleFeeds(self, state) -> None:
        return
        drop = [tp for tp in self._pieces.values() if tp.zone == _ZONE_DROP]
        frame_ts = float(getattr(state, "ts", 0.0))
        if frame_ts != self._multi_drop_last_ts:
            self._multi_drop_last_ts = frame_ts
            self._multi_drop_streak = self._multi_drop_streak + 1 if len(drop) > 1 else 0
        threshold = max(1, int(self.ctx.config.multi_feed_confirm_reads))
        if self._multi_drop_streak < threshold:
            return
        # Bind this whole clump under one multi_drop_group id. Reuse an existing
        # group already present in the drop zone so a third piece joining a known
        # clump is tied to the same logical multi-drop rather than starting a new one.
        group = next(
            (tp.multi_drop_group for tp in drop if tp.multi_drop_group is not None),
            None,
        )
        if group is None:
            self._multi_drop_seq += 1
            group = self._multi_drop_seq
        for tp in drop:
            if not tp.double_feed:
                self._markDoubleFeed(tp, group)

    def _markDoubleFeed(self, tp: _TrackedPiece, group: int) -> None:
        # Two+ pieces in the drop zone at once: classification can't be trusted, so
        # skip it and route the piece to the misc bin. It still rides the normal
        # bucket-brigade (staged, then ejected) — just to misc. All members of the
        # clump share one multi_drop_group so they read as a single multi-drop.
        tp.double_feed = True
        tp.multi_drop_group = group
        tp.capture_done = True
        tp.result_applied = True
        self.noteProgress()
        self._ensureKnownObject(tp)
        obj = tp.known_object
        if obj is not None:
            obj.classification_status = ClassificationStatus.multi_drop_fail
            obj.part_id = None
            tp.worker.emitKnownObject()
        self.logger.warning(
            f"{LOG_TAG} double feed -> misc (track={tp.track_id}, group={group})"
        )

    # --------------------------------------------------- ordered-queue accessors

    def _headPiece(self) -> Optional[_TrackedPiece]:
        # The head of the queue: the most-forward piece that has LEFT the drop zone
        # (in precise, the exit approach, or the unnamed gap between drop and
        # precise). This is the piece we classify-aim and eject next. Including the
        # gap (zone NONE) is what keeps a clump piece that overshot precise, or a
        # stray that landed mid-channel, from being stranded.
        fwd = [tp for tp in self._pieces.values() if tp.zone != _ZONE_DROP]
        if not fwd:
            return None
        return min(fwd, key=lambda tp: tp.gap_to_exit if tp.gap_to_exit is not None else 1e9)

    def _dropPiece(self) -> Optional[_TrackedPiece]:
        drop = [tp for tp in self._pieces.values() if tp.zone == _ZONE_DROP]
        if not drop:
            return None
        return min(drop, key=lambda tp: tp.gap_to_exit if tp.gap_to_exit is not None else 1e9)

    def _isMultiPieceDrain(self) -> bool:
        """True specifiek als het voorste (head) stukje minder dan
        _MULTI_DROP_PROXIMITY_DEG van het eerstvolgende forward-stukje af
        ligt — dus ECHT dicht bij elkaar in/rond de precisie-zone, niet
        zomaar 'er zijn toevallig 2+ stukjes ergens op het hele kanaal'.
        Elke aanroep herberekend met de op dat moment verse gap_to_exit-
        waarden (geen vastgezette toestand)."""
        fwd = sorted(
            (
                tp for tp in self._pieces.values()
                if tp.zone != _ZONE_DROP and tp.gap_to_exit is not None
            ),
            key=lambda tp: tp.gap_to_exit,
        )
        if len(fwd) < 2:
            return False
        return (fwd[1].gap_to_exit - fwd[0].gap_to_exit) < _MULTI_DROP_PROXIMITY_DEG

    def _maxSafeMove(self, exclude: Optional["_TrackedPiece"]) -> float:
        """Begrens een beweging zodat GEEN ENKEL ander, al-wachtend stukje
        onbedoeld voorbij de exit-zone wordt geduwd.

        Bij 1 stukje (geen andere wachtenden): geen extra begrenzing nodig.

        Bij meerdere stukjes: GEEN vooraf-berekende 'veilige afstand' op basis
        van een momentopname (bleek onveilig bij <40 graden tussenruimte) —
        in plaats daarvan een hele kleine, vaste stap. Elke tick, zolang het
        platform tussendoor stilstaat, wordt _observe() opnieuw aangeroepen
        (zie step()) en dus zijn gap_to_exit-waarden voor ALLE stukjes vers —
        de volgende stap wordt dus altijd met actuele data bepaald, nooit met
        een afstand die aan het begin van een langere beweging is vastgezet."""
        if not self._isMultiPieceDrain():
            return float("inf")
        return _MULTI_DRAIN_STEP_DEG

    # -------------------------------------------- capture / classify / aim chute

    def _captureDropPieces(self, perception_service, now: float) -> None:
        # Photograph pieces ONLY while they sit at rest in the drop zone (the
        # user's rule). Each piece is cropped from its OWN tracked bbox, so two
        # pieces never cross-contaminate each other's burst.
        raw = None
        for tp in list(self._pieces.values()):
            if tp.zone != _ZONE_DROP or tp.capture_done or tp.double_feed:
                continue
            if raw is None:
                raw = perception_service.read_bboxes_and_frame(4)
                if raw is None:
                    return
            _bboxes, perc_frame = raw
            self._ensureKnownObject(tp)  # real drop arrival -> becomes a UI piece
            ctx = tp.worker.ctx
            if ctx.capturing_started_at == 0.0:
                ctx.capturing_started_at = now
            self._cropBurstFrame(tp.worker, tp.bbox, perc_frame)
            done, reason = tp.worker.burstCaptureComplete(ctx, now)
            if done:
                tp.capture_done = True
                self.noteProgress()
                if tp.is_merged_multi:
                    tp.result_applied = True
                    self.logger.warning(
                        f"{LOG_TAG} track={tp.track_id} is merged (2+ detecties "
                        f"samengevoegd) — classificatie overgeslagen, naar default"
                    )
                    self._ensureKnownObject(tp)
                    obj = tp.known_object
                    if obj is not None:
                        obj.classification_status = ClassificationStatus.unknown
                        obj.part_id = None
                        tp.worker.emitKnownObject()
                    continue
                ctx.classify_started_at = now
                caps = list(ctx.captured_crops)
                if caps:
                    tp.worker.spawnClassifyThread(caps)
                else:
                    ctx.classification_error = "no_captures"
                self.logger.info(
                    f"{LOG_TAG} captured track={tp.track_id} "
                    f"({len(caps)} crops, stop={reason}); classifying"
                )

    def _retryWithFreshCapture(self, perception_service, tp: "_TrackedPiece", now: float) -> None:
        raw = perception_service.read_bboxes_and_frame(4)
        ctx = tp.worker.ctx
        if raw is not None:
            _bboxes, perc_frame = raw
            self._cropBurstFrame(tp.worker, tp.bbox, perc_frame)
        with ctx.classify_lock:
            ctx.classification_result = None
            ctx.classification_error = None
        ctx.classify_started_at = now
        caps = list(ctx.captured_crops)
        if caps:
            tp.worker.spawnClassifyThread(caps)

    def _applyResults(self, perception_service, now: float) -> None:
        for tp in self._pieces.values():
            if tp.result_applied or tp.double_feed:
                continue
            if tp.is_merged_multi:
                self.logger.warning(
                    f"{LOG_TAG} track={tp.track_id} is merged (laat ontdekt, "
                    f"na classificatiestart) — resultaat overschreven naar default"
                )
                self._ensureKnownObject(tp)
                obj = tp.known_object
                if obj is not None:
                    obj.classification_status = ClassificationStatus.unknown
                    obj.part_id = None
                    tp.worker.emitKnownObject()
                tp.result_applied = True
                self.noteProgress()
                continue
            ctx = tp.worker.ctx
            if ctx.classify_started_at == 0.0:
                continue
            with ctx.classify_lock:
                result = ctx.classification_result
                error = ctx.classification_error
            if result is not None:
                tp.worker.updateKnownObjectWithResult(result, error)
                # GEPATCHT: een geldig antwoord van Brickognize zonder match
                # (not_found — "echt onherkend", geen netwerk/API-fout) kreeg
                # nooit een retry, in tegenstelling tot echte fouten. Geef
                # het ook een verse-foto-kans voordat het definitief blijft.
                obj = tp.known_object
                is_not_found = (
                    obj is not None
                    and obj.classification_status == ClassificationStatus.not_found
                )
                if is_not_found and tp.classify_retries < _CLASSIFY_MAX_RETRIES:
                    tp.classify_retries += 1
                    self.logger.warning(
                        f"{LOG_TAG} not_found track={tp.track_id} "
                        f"— retry {tp.classify_retries}/{_CLASSIFY_MAX_RETRIES} met verse foto"
                    )
                    self._retryWithFreshCapture(perception_service, tp, now)
                    self.noteProgress()
                else:
                    tp.result_applied = True
                    self.noteProgress()
            elif error is not None:
                if tp.classify_retries < _CLASSIFY_MAX_RETRIES:
                    tp.classify_retries += 1
                    self.logger.warning(
                        f"{LOG_TAG} classify failed (error={error}) track={tp.track_id} "
                        f"— retry {tp.classify_retries}/{_CLASSIFY_MAX_RETRIES} met verse foto"
                    )
                    self._retryWithFreshCapture(perception_service, tp, now)
                    self.noteProgress()
                else:
                    self.logger.warning(
                        f"{LOG_TAG} classify failed after {tp.classify_retries} "
                        f"retries track={tp.track_id} — giving up (unknown)"
                    )
                    tp.worker.updateKnownObjectWithResult(result, error)
                    tp.result_applied = True
                    self.noteProgress()
            elif (now - ctx.classify_started_at) > ctx.config.classify_timeout_s:
                self.logger.error(f"{LOG_TAG} classify timeout track={tp.track_id} -> unknown")
                tp.worker.updateKnownObjectWithResult(None, "timeout")
                tp.result_applied = True
                self.noteProgress()

    def _aimChuteForHead(self, perception_service, now: float) -> None:
        # Hand the head to distribution so the chute aims while the next piece is
        # captured (the throughput overlap). Distribution has a single slot, so
        # only ever place the head; the next piece is placed after this one ejects
        # and frees the slot.
        tp = self._headPiece()
        if tp is None or tp.placed:
            return
        if not tp.result_applied:
            if tp.worker.ctx.classify_started_at == 0.0 and (now - tp.created_at) > _STRAY_MISC_S:
                self._ensureKnownObject(tp)
                if tp.classify_retries < _CLASSIFY_MAX_RETRIES:
                    tp.classify_retries += 1
                    self.logger.warning(
                        f"{LOG_TAG} stray head track={tp.track_id} never classified "
                        f"— attempting real classification (try {tp.classify_retries}/"
                        f"{_CLASSIFY_MAX_RETRIES}) before giving up"
                    )
                    self._retryWithFreshCapture(perception_service, tp, now)
                    self.noteProgress()
                    return
                obj0 = tp.known_object
                if obj0 is not None:
                    obj0.classification_status = ClassificationStatus.unknown
                    obj0.part_id = None
                    tp.worker.emitKnownObject()
                tp.result_applied = True
                self.logger.warning(
                    f"{LOG_TAG} stray head track={tp.track_id} still not classified "
                    f"after {tp.classify_retries} attempt(s) -> misc"
                )
            else:
                return
        self._ensureKnownObject(tp)
        obj = tp.known_object
        if obj is None:
            return
        if tp.is_merged_multi and obj.part_id is not None:
            # LAATSTE VANGNET: merge-vlag kwam pas binnen NADAT dit stukje al
            # een echte classificatie + result_applied=True had (bv. tijdens
            # lang wachten in precisie, terwijl een nieuw stukje ernaast
            # landde) — de _applyResults-override slaat dit stukje dan al
            # over (result_applied is al True). Dit is de allerlaatste plek
            # vóór het definitief vastleggen van het bakje, dus hier alsnog
            # forceren naar unknown.
            self.logger.warning(
                f"{LOG_TAG} track={tp.track_id} is merged (heel laat ontdekt, "
                f"vlak voor bakje-toewijzing) — alsnog overschreven naar default"
            )
            obj.classification_status = ClassificationStatus.unknown
            obj.part_id = None
        if obj.part_id is None and obj.classification_status in (
            ClassificationStatus.pending,
            ClassificationStatus.classifying,
        ):
            obj.classification_status = ClassificationStatus.unknown
        self.transport.placePieceForDistribution(obj)
        tp.placed = True
        self.noteProgress()
        self.logger.info(
            f"{LOG_TAG} aiming chute for head track={tp.track_id} "
            f"(status={obj.classification_status})"
        )

    def _headReady(self, tp: _TrackedPiece) -> bool:
        # Classified AND the chute is physically aimed for this piece.
        obj = tp.known_object
        return bool(
            tp.placed
            and self.shared.distribution_ready
            and obj is not None
            and obj.stage == PieceStage.distributing
        )

    # ----------------------------------------------------------------- movement

    def _maybeStartRotation(self) -> None:
        # PRIORITY: drain the forward zone (precise + exit-approach + the gap)
        # COMPLETELY, one piece at a time, before ever staging a new drop piece
        # forward. Eject and stage used to run back-to-back as one continuous
        # rotation whenever a drop piece was ready — which meant a piece
        # already sitting in precise could get dragged along by the SAME
        # motor move that was converging a totally different (older) head onto
        # the fall-off. Decoupling them so staging only ever fires once the
        # forward zone reads fully empty (_headPiece() is None) removes that
        # overlap entirely: each eject is its own rotation, and a new piece
        # only enters precise once nothing is left ahead of it to drag along.
        # HARDE VOORWAARDE, VOOR ALLES: als er een stukje in drop ligt dat nog
        # niet klaar is met zijn eigen foto-burst, mag er NIKS bewegen — ook
        # geen eject. _captureDropPieces() draait namelijk ALLEEN tijdens
        # WAITING (stopped); zodra het platform beweegt (eject OF stage) wordt
        # elk nog-ongefotografeerd stukje in drop gewoon fysiek meegesleurd
        # (het is hetzelfde platform) zonder ooit een foto te krijgen —
        # bevestigd gedrag: 'soms komt er een steentje in precisie zonder
        # foto'. Wachten hier kost niks: _captureDropPieces() krijgt gewoon
        # een volgende tick opnieuw de kans om de burst af te maken.
        uncaptured_in_drop = any(
            tp.zone == _ZONE_DROP and not tp.capture_done and not tp.double_feed
            for tp in self._pieces.values()
        )
        if uncaptured_in_drop:
            return

        head = self._headPiece()
        if head is not None:
            if self._headReady(head):
                self._eject_target = head
                self._stage_target = None
                self._enterPhase(_Phase.EJECTING)
                self.logger.info(
                    f"{LOG_TAG} ROTATE: eject track={head.track_id} (draining forward zone)"
                )
            # Not ready yet — wait. Capture/classify of the drop piece keeps
            # running in the meantime (WAITING runs _captureDropPieces every
            # tick regardless of how many forward pieces are left to drain);
            # it just won't STAGE until this returns to a fully empty read.
            return
        # Forward zone is empty -> safe to bring the next drop-zone piece(s) in.
        # Wait for EVERY piece currently in drop to finish its own photo burst
        # before staging anything — otherwise a piece still mid-burst gets
        # dragged out of the drop zone by a move sized for a DIFFERENT (already
        # finished) drop piece, ending its burst early / with too few crops.
        drop_all = [tp for tp in self._pieces.values() if tp.zone == _ZONE_DROP]
        if not drop_all:
            return
        if not all(tp.capture_done for tp in drop_all):
            return
        drop = self._dropPiece()
        if drop is None:
            return
        self._stage_target = drop
        self._eject_target = None
        self._enterPhase(_Phase.STAGING)
        self.logger.info(
            f"{LOG_TAG} ROTATE: stage track={drop.track_id} "
            f"(forward zone empty, all {len(drop_all)} drop piece(s) captured)"
        )

    def _ejecting(self, state, stopped: bool, now: float) -> None:
        target = self._eject_target
        if target is None:
            self._enterPhase(_Phase.WAITING)
            return
        gone_for = now - target.last_seen
        timed_out = (now - self._phase_started_at) > _EJECT_TIMEOUT_S
        if gone_for >= _EJECT_GONE_CONFIRM_S or timed_out:
            # Track id gone (debounced) == the piece dropped off the fall-off ==
            # ejected. Commit it to distribution; the chute was already aimed.
            self.transport.advanceTransport()
            if timed_out and gone_for < _EJECT_GONE_CONFIRM_S:
                self.logger.warning(
                    f"{LOG_TAG} EJECT timeout track={target.track_id} — committing anyway"
                )
            else:
                self.logger.info(f"{LOG_TAG} ejected track={target.track_id} (id gone)")
            self._eject_target = None
            # Back to WAITING, not straight to STAGING: _maybeStartRotation
            # re-checks the forward zone from scratch, so a second (or third)
            # forward piece gets its OWN eject cycle before anything is staged.
            self._enterPhase(_Phase.WAITING)
            return
        if gone_for > 0.0:
            return  # id missing (likely just dropped) — stop pushing, let it confirm
        if stopped:
            gap = state.exit_com_forward_to_center_deg
            if gap is not None and gap > self.ctx.config.discharge_center_tolerance_deg:
                move = min(self.ctx.config.discharge_max_move_output_deg, gap)
                move = min(move, self._maxSafeMove(exclude=target))
                speed = self.ctx.config.discharge_speed_usteps_per_s
                if self._isMultiPieceDrain():
                    speed = int(speed * _MULTI_PIECE_SPEED_FACTOR)
                self.startOutputMove(C4_TRAVEL_SIGN * move, speed)

    def _staging(self, state, stopped: bool, now: float) -> None:
        # Advance the platter until the DROP ZONE IS CLEAR — i.e. the new piece and
        # any multi-drop siblings have all left the drop zone (into the holding
        # area). Keying on "drop clear" rather than "one chosen piece reached
        # precise" is what moves a clump through together instead of stranding the
        # trailing piece.
        if (now - self._phase_started_at) > _STAGE_TIMEOUT_S:
            self.logger.warning(f"{LOG_TAG} STAGE timeout — giving up")
            self._stage_target = None
            self._enterPhase(_Phase.WAITING)
            return
        if not stopped:
            return
        drop_clear = (not state.in_drop) and not any(
            tp.zone == _ZONE_DROP for tp in self._pieces.values()
        )
        if drop_clear:
            self.logger.info(f"{LOG_TAG} staged -> holding (drop clear)")
            self._stage_target = None
            self._enterPhase(_Phase.WAITING)
            return
        # Size the nudge by the leading piece's gap to the precise entry so the head
        # converges onto the holding band; once the leading piece is already at/past
        # precise (gap <= tol) but the drop zone still isn't clear, fall back to a
        # fixed step to keep pushing the clump out.
        gap = state.exit_com_forward_to_precise_deg
        move = _STAGE_STEP_DEG
        tol = self.ctx.config.precise_center_tolerance_deg
        if gap is not None:
            lead_to_exit = state.exit_com_forward_deg
            # comForwardToPreciseEntryDeg wraps to (-180, 180]; a piece that lands
            # far up the drop zone reads as a small/negative gap when it is really a
            # near-full turn short. Un-wrap when the leading gap-to-exit shows it is
            # clearly upstream.
            if gap <= tol and lead_to_exit is not None and lead_to_exit > 180.0:
                gap += 360.0
            if gap > tol:
                move = min(self.ctx.config.discharge_max_move_output_deg, gap)
        move = min(move, self._maxSafeMove(exclude=self._stage_target))
        speed = self.ctx.config.precise_converge_speed_usteps_per_s
        if self._isMultiPieceDrain():
            speed = int(speed * _MULTI_PIECE_SPEED_FACTOR)
        self.startOutputMove(C4_TRAVEL_SIGN * move, speed)

    def _enterPhase(self, phase: _Phase) -> None:
        # Deliberately NOT a watchdog progress credit: the eject/stage timeouts
        # re-enter phases every _*_TIMEOUT_S, so a wedged piece would ping-pong
        # STAGING <-> WAITING forever and never trip the stall incident. Real
        # progress is credited where pieces demonstrably move or complete a
        # milestone instead.
        self._phase = phase
        self._phase_started_at = time.monotonic()

    # ------------------------------------------------------------------ helpers

    def _cropBurstFrame(self, worker: Rev01BaseState, bbox, perc_frame) -> None:
        ctx = worker.ctx
        if perc_frame.bgr is None or bbox is None:
            return
        frame_ts = float(perc_frame.timestamp)
        if frame_ts <= ctx.last_capture_frame_ts:
            return
        crop = self.cv.cropBbox(perc_frame.bgr, bbox, ctx.config.crop_padding_px)
        if crop is None:
            return
        sharp = self.sharpness(crop)
        quality = crop_quality.scoreCrop(crop)
        ctx.captured_crops.append(crop)
        ctx.captured_crop_sharpness.append(sharp)
        ctx.captured_crop_quality.append(quality)
        ctx.captured_crop_timestamps.append(frame_ts)
        ctx.last_capture_frame_ts = frame_ts
        obj = ctx.known_object
        if obj is not None:
            encoded = self.encodeFrame(crop)
            if encoded is not None:
                obj.latest_captured_crop = encoded
                obj.latest_captured_crop_ts = frame_ts
                obj.recognition_image_set.append(
                    RecognitionImage(
                        image=encoded,
                        source="c4_burst",
                        used=False,
                        ts=frame_ts,
                        channel=4,
                        created_at=frame_ts,
                        sharpness=sharp,
                    )
                )
            worker.emitKnownObject()

    def cleanup(self) -> None:
        for tp in self._pieces.values():
            try:
                tp.worker.abandonInFlightObject("two-piece classification channel teardown")
            except Exception:
                pass
        self._pieces = {}
        self._phase = _Phase.WAITING
        self._eject_target = None
        self._stage_target = None
        self._multi_drop_streak = 0
        self._multi_drop_last_ts = -1.0
        # Fresh watchdog window on the next start — a pause must not count
        # toward "stalled".
        self.last_progress_at = time.monotonic()
        self.ctx.reset()
        self.ctx.known_object = None
