# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""フレームの切り出し直し (core/rf/frame_refine.py) and its use in the sync correlator."""
import numpy as np
import pytest

from core.rf import frame_refine
from core.rf.frame_refine import FRAME, SYNC_WORD, refine_frame, ring_position

SPS = 62500 / 2400


def _waveform(symbols, start, length, sps=SPS):
    """Nyquist (raised-cosine, rolloff 0.2) pulse train: exactly the symbol at each symbol centre."""
    n = np.arange(length, dtype=np.float64)
    out = np.zeros(length)
    for k, value in enumerate(symbols):
        t = (n - start - k * sps) / sps
        near = np.abs(t) < 12
        tt = t[near]
        with np.errstate(divide="ignore", invalid="ignore"):
            rc = np.sinc(tt) * np.cos(np.pi * 0.2 * tt) / (1 - (0.4 * tt) ** 2)
        rc[~np.isfinite(rc)] = np.pi / 4 * np.sinc(1 / 0.4)
        out[near] += value * rc
    return out


def _frame(seed):
    rng = np.random.default_rng(seed)
    return np.concatenate((SYNC_WORD, rng.choice([-3.0, -1.0, 1.0, 3.0], FRAME - len(SYNC_WORD))))


@pytest.mark.parametrize("inverted", [False, True])
def test_a_frame_off_level_and_off_timing_is_read_again_cleanly(inverted):
    truth = _frame(1) * (-1 if inverted else 1)
    start = 40.3 * SPS
    clean = _waveform(truth, start, int((FRAME + 90) * SPS))
    rng = np.random.default_rng(2)
    # Level 0.7 off, 0.8 x the gain, a little noise; the loop sampled 1.4 symbols late.
    received = 0.7 + 0.8 * clean + rng.normal(0, 0.12, len(clean))
    guess = start + 1.4 * SPS
    naive = np.interp(guess + np.arange(FRAME) * SPS, np.arange(len(received)), received)
    assert np.sum(np.sign(naive - 2) != np.sign(truth - 2)) > 20       # read where the loop sampled: wrong

    frame = refine_frame(received, guess, SPS, inverted=inverted)
    assert frame is not None and frame.dtype == np.float32
    levels = np.array([-3, -1, 1, 3])
    np.testing.assert_array_equal(levels[np.argmin(np.abs(frame[:, None] - levels), axis=1)], truth)


def test_symbol_gain_is_applied_before_the_level_checks():
    truth = _frame(3)
    received = _waveform(truth, 20 * SPS, int((FRAME + 60) * SPS)) / 5.0   # the bank's scale before post_sync_gain
    assert refine_frame(received, 20 * SPS, SPS) is None                    # gain 0.2: outside the accepted range
    frame = refine_frame(received, 20 * SPS, SPS, symbol_gain=5.0)
    np.testing.assert_allclose(frame, truth, atol=0.05)


def test_a_tail_shorter_than_a_frame_gives_nothing():
    assert refine_frame(np.zeros(int(100 * SPS)), 0.0, SPS) is None


def test_ring_position_counts_back_from_the_last_symbol():
    # The last symbol lies sps - 3.5 samples before the unconsumed filter outputs.
    assert ring_position(1000, 10, SPS, 0) == pytest.approx(1000 - 10 - (SPS - 3.5))
    assert ring_position(1000, 10, SPS, 3) == pytest.approx(1000 - 10 - (SPS - 3.5) - 3 * SPS)
    assert frame_refine.tail_length(SPS, 200, 30) > (200 + frame_refine.WINDOW_SYMBOLS) * SPS + 30


def test_ring_position_matches_the_c_channel_bank():
    """The symbols the bank output are found again in its matched-filter ring."""
    pytest.importorskip("gnuradio")
    from core.rf import channel_bank
    if not channel_bank.available():
        pytest.skip("chanbank library not built")
    from test_channel_bank import _dsp, _signal
    dsp = _dsp(1, -60)
    dsp.set_lookback(20000)
    x = _signal(4.0, 3, offset_hz=50, snr_db=30)
    position, found, output = 0, [], []
    while position + 777 <= len(x):
        out = dsp.process([x[position:position + 777]], 777)[0]
        position += 777
        if position < 2 * 6250 or len(out) < 5:
            continue
        tail, pending = dsp.lookback(0), dsp.pending(0)
        for back in range(4):
            at = ring_position(len(tail), pending, dsp.sps, back)
            found.append(np.interp(at, np.arange(len(tail)), tail))
            output.append(out[-1 - back])
    found, output = np.array(found), np.array(output)
    assert len(found) > 20
    # Linear interpolation against the bank's MMSE interpolator: 2 % of the symbols'
    # rms at the mapped position (measured), 4 % one sample off, 15 % three off.
    assert np.sqrt(np.mean((found - output) ** 2)) < 0.03 * np.sqrt(np.mean(output ** 2))


# ---------------------------------------------------------------------------
# In the sync correlator


@pytest.fixture
def correlator(tmp_path, monkeypatch):
    pytest.importorskip("gnuradio")
    import core.rf.sync_word_correlator as correlator_mod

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
            from ipc.message_schema import FramePacket
            self.packets.append(FramePacket.decode(payload))
            return True

        def close(self):
            pass

    monkeypatch.setattr(correlator_mod, "StatusPublisher", Silent)
    block = correlator_mod.SyncWordCorrelator(channel_count=1, error_threshold_ratio=0.13, transport=Wire())
    block.flywheel_probe = False
    yield block
    block.stop()


def _run_frame(block, frame):
    symbols = np.concatenate((np.zeros(30), frame, np.zeros(10))).astype(np.float32)
    block.work([symbols], [])
    detected = [p for p in block.transport.packets if p.flags & 1]
    assert len(detected) == 1
    return detected[0]


def test_a_differing_re_extraction_rides_along_as_a_second_candidate(correlator):
    from ipc.message_schema import FRAME_FLAG_DUAL
    truth = _frame(4)
    other = truth.copy()
    other[100] = -other[100]
    calls = []

    def source(index, back, inverted):
        calls.append((index, back, inverted))
        return other.astype(np.float32)

    correlator.refine_source = source
    packet = _run_frame(correlator, truth)
    assert packet.flags & FRAME_FLAG_DUAL and len(packet.symbols) == 2 * FRAME
    np.testing.assert_array_equal(packet.symbols[:FRAME], (truth * 16).astype(np.int8))
    np.testing.assert_array_equal(packet.symbols[FRAME:], (other * 16).astype(np.int8))
    # The frame starts after 30 symbols; the batch ends 10 symbols after the frame.
    assert calls == [(0, 10 + FRAME - 1, False)]
    assert correlator.refine_sent == [1]


@pytest.mark.parametrize("result", ["same", "none", "error"])
def test_no_second_candidate_without_a_different_reading(correlator, result):
    from ipc.message_schema import FRAME_FLAG_DUAL
    truth = _frame(5)

    def source(index, back, inverted):
        if result == "error":
            raise RuntimeError("ring gone")
        return None if result == "none" else (truth * 1.1).astype(np.float32)   # same decisions

    correlator.refine_source = source
    packet = _run_frame(correlator, truth)
    assert not packet.flags & FRAME_FLAG_DUAL and len(packet.symbols) == FRAME


def test_the_environment_switch_turns_it_off(correlator):
    correlator.frame_refine = False
    correlator.refine_source = lambda *args: -_frame(6).astype(np.float32)
    assert len(_run_frame(correlator, _frame(6)).symbols) == FRAME
