# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""両方式で復調 (--dual-demod): slot pairing in the RF backend, choice in the protocol service."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("gnuradio.gr")

from core.protocol import dual_select  # noqa: E402
from core.protocol.frame_layout import encode_soft_symbols  # noqa: E402
from core.rf.dual_demod import STANDARD, WEAK, DualFrameSelector, _Port  # noqa: E402
from ipc.message_schema import (FRAME_FLAG_DUAL, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_LOOKBACK,  # noqa: E402
                                FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_SYNC_DETECTED, FramePacket)

RATE = 6250.0
FRAME = 192 * RATE / 2400     # input samples per frame


class Wire:
    def __init__(self):
        self.packets = []

    def send(self, payload):
        self.packets.append(FramePacket.decode(payload))
        return True

    def close(self):
        pass


def correlator():
    return SimpleNamespace(symbols_seen=[0], last_frame_start=[None], fly_next=[None])


def frame(value, flags=FRAME_FLAG_SYNC_DETECTED, ns=0, missed=7):
    return FramePacket(sequence=99, monotonic_ns=ns, channel_id=1, flags=flags | FRAME_FLAG_SOFT_SYMBOLS,
                       symbols=np.full(192, value, np.int8), missed=missed).encode()


@pytest.fixture
def rig():
    wire = Wire()
    selector = DualFrameSelector(wire, 1, RATE)
    chains = [correlator(), correlator()]
    ports = [_Port(selector, chain, chains[chain]) for chain in (STANDARD, WEAK)]
    for chain, c in enumerate(chains):
        selector.begin_batch(chain, c, 0.0)
    return SimpleNamespace(wire=wire, selector=selector, chains=chains, ports=ports)


def detect(rig, chain, slot, value, offset=0, missed=7):
    rig.chains[chain].last_frame_start[0] = slot * 192 + offset
    rig.ports[chain].send(frame(value, missed=missed))


def finish(rig):
    rig.selector.now = 1e9
    rig.selector.flush()
    return rig.wire.packets


def test_slot_read_by_both_chains_goes_out_at_once_with_both_candidates(rig):
    detect(rig, STANDARD, 0, 16)
    detect(rig, WEAK, 0, 32, offset=5)       # filter delays differ by a few symbols
    rig.selector.flush()                      # no hold: both candidates are there
    [packet] = rig.wire.packets
    assert packet.flags & FRAME_FLAG_DUAL and packet.flags & FRAME_FLAG_SYNC_DETECTED
    assert list(packet.symbols[:192]) == [16] * 192 and list(packet.symbols[192:]) == [32] * 192
    assert packet.missed == 0 and packet.sequence == 0


def test_slot_one_chain_read_waits_until_the_other_chain_scanned_past_it(rig):
    detect(rig, STANDARD, 0, 16)
    rig.chains[WEAK].symbols_seen[0] = 192 + 50          # inside the slot's margin
    rig.selector.end_batch(WEAK, rig.chains[WEAK])
    rig.selector.flush()
    assert rig.wire.packets == []
    rig.chains[WEAK].symbols_seen[0] = 192 + 100         # past it, nothing there
    rig.selector.end_batch(WEAK, rig.chains[WEAK])
    rig.selector.flush()
    [packet] = rig.wire.packets
    assert not packet.flags & FRAME_FLAG_DUAL and list(packet.symbols) == [16] * 192


def test_a_stalled_chain_delays_a_slot_at_most_the_hold_limit(rig):
    detect(rig, STANDARD, 0, 16)
    rig.selector.now = 0.5 * RATE
    rig.selector.flush()
    assert rig.wire.packets == []
    rig.selector.now = 0.6 * RATE
    rig.selector.flush()
    assert len(rig.wire.packets) == 1


def test_missed_counts_only_slots_neither_chain_read(rig):
    detect(rig, STANDARD, 0, 16)
    detect(rig, WEAK, 0, 16)
    detect(rig, WEAK, 1, 32)                  # standard missed slot 1
    detect(rig, STANDARD, 2, 16)              # its own count would say missed=1
    detect(rig, STANDARD, 5, 16)              # slots 3 and 4: nobody
    packets = finish(rig)
    assert [p.missed for p in packets] == [0, 0, 0, 2]
    assert [bool(p.flags & FRAME_FLAG_DUAL) for p in packets] == [True, False, False, False]
    assert list(packets[1].symbols) == [32] * 192
    assert [p.sequence for p in packets] == [0, 1, 2, 3]


def test_a_chain_that_saw_more_slots_lowers_missed(rig):
    detect(rig, STANDARD, 0, 16)
    detect(rig, STANDARD, 6, 16, missed=0)    # its ghost filter dropped the frames between
    assert [p.missed for p in finish(rig)] == [0, 0]


def test_flywheel_slot_counts_from_last_detected_and_detection_wins(rig):
    detect(rig, STANDARD, 0, 16)
    rig.chains[STANDARD].fly_next[0] = 192
    rig.ports[STANDARD].send(frame(16, FRAME_FLAG_FLYWHEEL))
    detect(rig, WEAK, 1, 32)                  # the weak chain detected that slot
    rig.chains[WEAK].fly_next[0] = 2 * 192
    rig.ports[WEAK].send(frame(32, FRAME_FLAG_FLYWHEEL))
    packets = finish(rig)
    assert packets[1].flags & FRAME_FLAG_DUAL and packets[1].flags & FRAME_FLAG_SYNC_DETECTED
    assert not packets[1].flags & FRAME_FLAG_FLYWHEEL
    assert packets[2].flags & FRAME_FLAG_FLYWHEEL and packets[2].missed == 1


def test_lookback_burst_of_the_other_chain_is_dropped(rig):
    rig.ports[STANDARD].send(frame(16, FRAME_FLAG_LOOKBACK, ns=5))
    rig.ports[WEAK].send(frame(32, FRAME_FLAG_LOOKBACK, ns=6))
    assert len(rig.wire.packets) == 1 and rig.wire.packets[0].flags & FRAME_FLAG_LOOKBACK


def test_band_switch_reset_drops_pending_slots(rig):
    detect(rig, STANDARD, 0, 16)
    rig.selector.reset()
    assert finish(rig) == []


@pytest.fixture
def traffic():
    data = json.loads((Path(__file__).parent / "fixtures/ralcwi_ch15_frames.json").read_text(encoding="utf-8"))
    bits = np.unpackbits(np.frombuffer(bytes.fromhex(data["frames"][1]["normalized_frame_hex"]), np.uint8))
    return np.array([1, 3, -1, -3], np.float32)[bits.reshape(-1, 2) @ np.array([2, 1])]


@pytest.mark.parametrize("clean_first", [True, False])
def test_protocol_keeps_the_candidate_that_decodes(traffic, clean_first):
    noisy = traffic.copy()
    noisy[40:120] = -noisy[40:120]            # breaks the control channel
    clean, bad = encode_soft_symbols(traffic), encode_soft_symbols(noisy)
    pair = np.concatenate((clean, bad) if clean_first else (bad, clean))
    packet = FramePacket(sequence=1, monotonic_ns=0, channel_id=3,
                         flags=FRAME_FLAG_DUAL | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_SYNC_DETECTED,
                         symbols=pair, missed=0)
    chosen = dual_select.resolve(FramePacket.decode(packet.encode()))
    assert not chosen.flags & FRAME_FLAG_DUAL and chosen.flags & FRAME_FLAG_SYNC_DETECTED
    np.testing.assert_array_equal(chosen.symbols, clean)


def test_the_decodable_one_of_several_candidates_is_kept(traffic):
    """Standard, its re-extraction, weak, its re-extraction: any position can win."""
    bad = traffic.copy()
    bad[40:120] = -bad[40:120]
    clean = encode_soft_symbols(traffic)
    for winner in range(4):
        candidates = [encode_soft_symbols(bad)] * 4
        candidates[winner] = clean
        packet = FramePacket(sequence=1, monotonic_ns=0, channel_id=3,
                             flags=FRAME_FLAG_DUAL | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_SYNC_DETECTED,
                             symbols=np.concatenate(candidates), missed=0)
        np.testing.assert_array_equal(dual_select.resolve(FramePacket.decode(packet.encode())).symbols, clean)


def test_a_perfect_first_candidate_skips_decoding_the_others(traffic, monkeypatch):
    from ipc.message_schema import FRAME_FLAG_INVERTED
    clean = encode_soft_symbols(-traffic)          # a RALCWI frame: inverted on air
    assert dual_select._score(clean, True) == dual_select.PERFECT
    scored = []
    real = dual_select._score
    monkeypatch.setattr(dual_select, "_score", lambda symbols, inverted, known=None: scored.append(1) or real(symbols, inverted, known))
    packet = FramePacket(sequence=1, monotonic_ns=0, channel_id=3,
                         flags=FRAME_FLAG_DUAL | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_INVERTED,
                         symbols=np.concatenate((clean, -clean, -clean)), missed=0)
    np.testing.assert_array_equal(dual_select.resolve(packet).symbols, clean)
    assert len(scored) == 1


def test_equal_candidates_keep_standard_and_plain_packets_pass(traffic):
    symbols = encode_soft_symbols(traffic)
    weak = symbols.copy()
    weak[-1] = weak[-1] - 1 if weak[-1] > 0 else weak[-1] + 1   # same decisions, different soft value
    packet = FramePacket(sequence=1, monotonic_ns=0, channel_id=3, flags=FRAME_FLAG_DUAL | FRAME_FLAG_SOFT_SYMBOLS,
                         symbols=np.concatenate((symbols, weak)), missed=0)
    np.testing.assert_array_equal(dual_select.resolve(packet).symbols, symbols)
    plain = FramePacket(sequence=1, monotonic_ns=0, channel_id=3, flags=FRAME_FLAG_SOFT_SYMBOLS,
                        symbols=symbols, missed=0)
    assert dual_select.resolve(plain) is plain


@pytest.mark.parametrize("damaged_first", [True, False])
def test_ralcwi_frame_keeps_the_candidate_whose_payload_passes_the_checks(traffic, damaged_first):
    from core.protocol.dewhiten import dewhiten
    from core.protocol.frame_layout import parse_frame_symbols
    from ipc.message_schema import FRAME_FLAG_INVERTED
    damaged = traffic.copy()
    damaged[[150, 163, 177, 190]] = np.where(np.abs(damaged[[150, 163, 177, 190]]) == 3, 1, 3) \
        * np.sign(damaged[[150, 163, 177, 190]])           # ±1/±3 slips in the voice payload only
    fields = parse_frame_symbols(dewhiten(traffic.astype(np.int8)))
    assert dual_select.ralcwi_check_errors(fields) == 0
    assert dual_select.ralcwi_check_errors(parse_frame_symbols(dewhiten(damaged.astype(np.int8)))) > 0
    # On air RALCWI is inverted; both candidates keep an intact SACCH.
    clean, bad = encode_soft_symbols(-traffic), encode_soft_symbols(-damaged)
    pair = np.concatenate((bad, clean) if damaged_first else (clean, bad))
    packet = FramePacket(sequence=1, monotonic_ns=0, channel_id=42,
                         flags=FRAME_FLAG_DUAL | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_INVERTED,
                         symbols=pair, missed=0)
    chosen = dual_select.resolve(FramePacket.decode(packet.encode()))
    np.testing.assert_array_equal(chosen.symbols, clean)


def test_reversed_polarity_frames_wait_for_a_passing_frame_and_keep_the_call_head(traffic):
    from std_t98_multi_protocol_service import RALCWI_CALL_HOLD_SECONDS, ralcwi_release
    from core.protocol.dewhiten import dewhiten
    from core.protocol.frame_layout import parse_frame_symbols
    good = parse_frame_symbols(dewhiten(traffic.astype(np.int8)))
    noise = np.random.default_rng(1).choice([-3, -1, 1, 3], 192).astype(np.int8)
    bad = parse_frame_symbols(dewhiten(noise))
    assert dual_select.ralcwi_check_errors(bad) > 0
    ctx = SimpleNamespace()
    assert ralcwi_release(ctx, "a", bad, 10.0) == []              # noise cannot open a RALCWI call
    assert ralcwi_release(ctx, "b", bad, 10.04) == []
    assert ralcwi_release(ctx, "c", good, 10.08) == ["a", "b", "c"]   # the head of the call is kept
    assert ralcwi_release(ctx, "d", bad, 10.12) == ["d"]          # errors inside a call
    # Noise alone is never released, and old held frames expire.
    other = SimpleNamespace()
    assert ralcwi_release(other, "n1", bad, 50.0) == []
    assert ralcwi_release(other, "n2", good, 50.0 + RALCWI_CALL_HOLD_SECONDS + 0.5) == ["n2"]
