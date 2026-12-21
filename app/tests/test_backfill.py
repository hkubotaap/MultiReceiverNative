# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""さかのぼり回収: frames before a transmission's first detected one, read back from the ring."""
import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("gnuradio")

import core.rf.sync_word_correlator as correlator_mod  # noqa: E402
from core.protocol.frame_layout import decode_soft_symbols, encode_soft_symbols  # noqa: E402
from ipc.message_schema import (FRAME_FLAG_BACKFILL, FRAME_FLAG_DUAL, FRAME_FLAG_FLYWHEEL,  # noqa: E402
                                FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_SYNC_DETECTED, FramePacket)

FRAME = 192
LEAD = 600          # symbols of silence before the detected frame: room for three slots


def _fixture_frame(index):
    data = json.loads((Path(__file__).parent / "fixtures/ralcwi_ch15_frames.json").read_text(encoding="utf-8"))
    bits = np.unpackbits(np.frombuffer(bytes.fromhex(data["frames"][index]["normalized_frame_hex"]), np.uint8))
    return np.array([1, 3, -1, -3], np.float32)[bits.reshape(-1, 2) @ np.array([2, 1])]


STATION = _fixture_frame(1)          # UserCode 0, MakerCode 1
OTHER = _fixture_frame(2)            # another station


def voice_variant(seed):
    """The same station's frame with other voice symbols (48..191): another slot of its call."""
    frame = STATION.copy()
    flip = 48 + np.random.default_rng(seed).choice(FRAME - 48, 60, replace=False)
    frame[flip] = -frame[flip]
    return frame


class Silent:
    def __init__(self, *args, **kwargs):
        pass

    def publish(self, *args, **kwargs):
        return False

    def close(self):
        pass


class Wire:
    def __init__(self):
        self.packets = []

    def send(self, payload):
        self.packets.append(FramePacket.decode(payload))
        return True

    def close(self):
        pass


@pytest.fixture
def correlator(monkeypatch):
    monkeypatch.setattr(correlator_mod, "StatusPublisher", Silent)
    block = correlator_mod.SyncWordCorrelator(channel_count=1, error_threshold_ratio=0.13, transport=Wire())
    block.flywheel_probe = False
    yield block
    block.stop()


def ring(slots):
    """refine_source over a ring holding ``slots`` {slot start: frame}; records what was asked."""
    asked = []

    def source(channel, back, inverted):
        slot = source.seen - 1 - back
        if slot < LEAD:                # (the detected frame's own re-extraction is not recorded)
            asked.append(slot)
        return slots.get(slot)
    source.asked = asked
    return source


def run(block, source, detected=STATION):
    block.refine_source = source
    symbols = np.concatenate((np.zeros(LEAD), detected, np.zeros(10))).astype(np.float32)
    source.seen = LEAD + FRAME + 10
    block.work([symbols], [])
    return block.transport.packets


def test_the_same_stations_frames_before_the_detected_one_go_out_first(correlator):
    early, late = voice_variant(1), voice_variant(2)
    source = ring({LEAD - 2 * FRAME: early, LEAD - FRAME: late})
    packets = run(correlator, source)
    assert [bool(p.flags & FRAME_FLAG_BACKFILL) for p in packets] == [True, True, False]
    assert all(p.flags & FRAME_FLAG_SYNC_DETECTED for p in packets)
    np.testing.assert_array_equal(decode_soft_symbols(packets[0].symbols), early)
    np.testing.assert_array_equal(decode_soft_symbols(packets[1].symbols), late)
    assert [p.missed for p in packets] == [0, 0, 0]
    assert packets[0].monotonic_ns < packets[1].monotonic_ns < packets[2].monotonic_ns
    assert correlator.backfill_sent == [1 + 1]


def test_an_unreadable_slot_in_between_is_counted_as_missed(correlator):
    source = ring({LEAD - 2 * FRAME: voice_variant(3)})       # the slot right before: nothing readable
    packets = run(correlator, source)
    assert [bool(p.flags & FRAME_FLAG_BACKFILL) for p in packets] == [True, False]
    assert packets[1].missed == 1                              # the detected frame follows a lost slot


def test_another_station_ends_the_search(correlator):
    source = ring({LEAD - FRAME: OTHER, LEAD - 2 * FRAME: voice_variant(4)})
    packets = run(correlator, source)
    assert len(packets) == 1 and not packets[0].flags & FRAME_FLAG_BACKFILL
    assert source.asked == [LEAD - FRAME]


def test_two_unreadable_slots_end_the_search(correlator):
    source = ring({LEAD - 3 * FRAME: voice_variant(5)})
    packets = run(correlator, source)
    assert len(packets) == 1
    assert source.asked == [LEAD - FRAME, LEAD - 2 * FRAME]


def test_a_slot_already_delivered_is_not_sent_again(correlator):
    early = voice_variant(6)
    correlator._sent_hard[0].append((np.sign(early) * (1 + 2 * (np.abs(early) > 2)), early.copy()))
    packets = run(correlator, ring({LEAD - FRAME: early}))
    assert len(packets) == 1


def test_a_detected_frame_that_is_no_traffic_frame_starts_no_search(correlator):
    source = ring({LEAD - FRAME: voice_variant(7)})
    packets = run(correlator, source, detected=_fixture_frame(0))     # RICH/SACCH do not read
    assert not any(p.flags & FRAME_FLAG_BACKFILL for p in packets)
    assert source.asked == []


def test_the_environment_switch_turns_it_off(correlator):
    correlator.backfill = False
    source = ring({LEAD - FRAME: voice_variant(8)})
    assert len(run(correlator, source)) == 1 and source.asked == []


def test_the_selectors_see_each_frames_own_slot(correlator):
    """send_start: the 両方式 / 2台受信 selectors time a backfill frame by its slot."""
    starts = []
    correlator.transport.send = lambda payload: starts.append(correlator.send_start[0]) or True
    run(correlator, ring({LEAD - FRAME: voice_variant(9)}))
    assert starts == [LEAD - FRAME, LEAD]
    assert correlator.send_start == [None]


# ---------------------------------------------------------------------------
# 両方式で復調: the other chain may have delivered the slot already


def _packet(frame, flags):
    return FramePacket(sequence=1, monotonic_ns=1_000, channel_id=1, flags=flags | FRAME_FLAG_SOFT_SYMBOLS,
                       symbols=encode_soft_symbols(frame), missed=0).encode()


def test_dual_selector_drops_a_backfill_frame_for_a_slot_already_delivered():
    from types import SimpleNamespace
    from core.rf.dual_demod import STANDARD, WEAK, DualFrameSelector
    wire = Wire()
    selector = DualFrameSelector(wire, 1, 6250.0)
    chains = [SimpleNamespace(symbols_seen=[0], last_frame_start=[None], fly_next=[None], send_start=[None])
              for _ in range(2)]
    for chain, c in enumerate(chains):
        selector.begin_batch(chain, c, 0.0)
    # Slot 0 detected; the weak chain's flywheel probe of slot 1 reads as this station and goes out.
    chains[STANDARD].send_start[0] = 0
    selector.offer(STANDARD, chains[STANDARD], _packet(voice_variant(12), FRAME_FLAG_SYNC_DETECTED))
    chains[WEAK].send_start[0] = 192
    selector.offer(WEAK, chains[WEAK], _packet(voice_variant(10), FRAME_FLAG_FLYWHEEL))
    selector.flush(final=True)
    assert len(wire.packets) == 2
    # Later the standard chain reads the same slot back: not sent a second time.
    chains[STANDARD].send_start[0] = 192
    selector.offer(STANDARD, chains[STANDARD], _packet(voice_variant(10), FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_BACKFILL))
    selector.flush(final=True)
    assert len(wire.packets) == 2 and selector.late_backfill == 1
    # A slot no chain delivered still goes out.
    chains[STANDARD].send_start[0] = 2 * 192
    selector.offer(STANDARD, chains[STANDARD], _packet(voice_variant(11), FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_BACKFILL))
    selector.flush(final=True)
    assert len(wire.packets) == 3 and not wire.packets[2].flags & FRAME_FLAG_DUAL


def test_dual_selector_frame_times_never_step_back():
    from types import SimpleNamespace
    from core.rf.dual_demod import STANDARD, DualFrameSelector
    wire = Wire()
    selector = DualFrameSelector(wire, 1, 6250.0)
    chain = SimpleNamespace(symbols_seen=[0], last_frame_start=[None], fly_next=[None], send_start=[None])
    selector.begin_batch(STANDARD, chain, 0.0)
    for slot, ns in ((0, 5_000), (192, 4_000)):
        chain.send_start[0] = slot
        payload = FramePacket(sequence=1, monotonic_ns=ns, channel_id=1,
                              flags=FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_SOFT_SYMBOLS,
                              symbols=encode_soft_symbols(voice_variant(slot)), missed=0).encode()
        selector.offer(STANDARD, chain, payload)
    selector.flush(final=True)
    assert [p.monotonic_ns for p in wire.packets] == [5_000, 5_001]
