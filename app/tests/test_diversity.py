# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""2台受信 (core/rf/diversity.py): clock mapping between two SDRs and slot selection."""
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("gnuradio.gr")

from core.rf import diversity  # noqa: E402
from core.rf.diversity import PRIMARY, SECONDARY, BatchClock, ClockMap, DiversitySelector, TimedPort  # noqa: E402
from ipc.message_schema import (FRAME_FLAG_DUAL, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_LOOKBACK,  # noqa: E402
                                FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_SYNC_DETECTED, FramePacket)

RATE = 6250.0
FRAME = 192 * RATE / 2400     # 500 samples


class Wire:
    def __init__(self):
        self.packets = []

    def send(self, payload):
        self.packets.append(FramePacket.decode(payload))
        return True

    def close(self):
        pass


def symbols(seed):
    return np.random.default_rng(seed).choice([-48, -16, 16, 48], 192).astype(np.int8)


def frame(data, flags=FRAME_FLAG_SYNC_DETECTED, channel=1, missed=0, ns=0):
    return FramePacket(sequence=7, monotonic_ns=ns, channel_id=channel, flags=flags | FRAME_FLAG_SOFT_SYMBOLS,
                       symbols=data, missed=missed).encode()


@pytest.fixture
def rig(monkeypatch):
    wire = Wire()
    selector = DiversitySelector(wire, 2, RATE, log=lambda *a, **k: None)
    floors = {PRIMARY: 0.0, SECONDARY: 0.0}
    selector.floors = [lambda ch: floors[PRIMARY], lambda ch: floors[SECONDARY]]
    clock = {"now": 1000.0}
    monkeypatch.setattr(diversity.time, "monotonic", lambda: clock["now"])
    return SimpleNamespace(wire=wire, selector=selector, floors=floors, clock=clock)


# The second SDR started 12.3 s later: its time t is the first's t + OFFSET.
OFFSET = 12.3 * RATE


def calibrate(rig, slots=range(3)):
    for slot in slots:
        data = symbols(100 + slot)
        rig.selector.offer_at(PRIMARY, frame(data), OFFSET + slot * FRAME)
        rig.selector.offer_at(SECONDARY, frame(data), slot * FRAME + 1.5)
    rig.floors[PRIMARY] = rig.floors[SECONDARY] = 1e9
    rig.selector.flush()
    rig.wire.packets.clear()


def test_until_the_clocks_are_mapped_only_the_first_receiver_goes_out(rig):
    rig.selector.offer_at(SECONDARY, frame(symbols(1)), 0.0)          # nothing to pair with yet
    rig.selector.offer_at(PRIMARY, frame(symbols(2)), OFFSET + FRAME)
    rig.selector.flush()
    assert [p.symbols.tolist() for p in rig.wire.packets] == [symbols(2).tolist()]
    assert not rig.selector.clock.ready and rig.selector.stats()["unpaired"] == 1


def test_a_frame_both_receivers_read_teaches_the_offset(rig):
    data = symbols(3)
    rig.selector.offer_at(SECONDARY, frame(data), 40.0)
    noisy = data.copy()
    noisy[:10] = -noisy[:10]                                           # 95 % the same
    rig.selector.offer_at(PRIMARY, frame(noisy), OFFSET + 42.0)
    assert rig.selector.clock.ready
    assert rig.selector.clock.to_primary(1000.0) == pytest.approx(1000.0 + OFFSET + 2.0)


def test_a_slot_both_read_goes_out_once_with_both_candidates(rig):
    calibrate(rig)
    first, second = symbols(10), symbols(11)
    # Each receiver's own count is an upper bound (it also lost slots the other read).
    rig.selector.offer_at(SECONDARY, frame(second, missed=4), 5 * FRAME + 3)
    rig.selector.offer_at(PRIMARY, frame(first, missed=3), OFFSET + 5 * FRAME)
    rig.selector.flush()
    (packet,) = rig.wire.packets
    assert packet.flags & FRAME_FLAG_DUAL and packet.flags & FRAME_FLAG_SYNC_DETECTED
    assert packet.symbols.tolist() == first.tolist() + second.tolist()    # the first receiver's first
    assert packet.missed == 2                                              # slots 3 and 4: neither read them


def test_a_slot_only_the_second_read_waits_for_the_first_to_pass_it(rig):
    calibrate(rig)
    rig.floors[PRIMARY] = OFFSET + 3 * FRAME          # the first receiver has not reached slot 4 yet
    rig.selector.offer_at(SECONDARY, frame(symbols(12), missed=5), 4 * FRAME)
    rig.selector.flush()
    assert rig.wire.packets == []
    rig.floors[PRIMARY] = OFFSET + 5 * FRAME          # ...now it has, without a frame there
    rig.selector.flush()
    (packet,) = rig.wire.packets
    assert packet.symbols.tolist() == symbols(12).tolist() and not packet.flags & FRAME_FLAG_DUAL
    assert packet.missed == 1                          # slot 3, counted on the common clock


def test_a_stalled_receiver_is_waited_for_only_so_long(rig):
    calibrate(rig)
    rig.floors[PRIMARY] = 0.0
    rig.selector.offer_at(SECONDARY, frame(symbols(13)), 4 * FRAME)
    rig.selector.flush()
    assert rig.wire.packets == []
    rig.clock["now"] += diversity.MAX_HOLD_SECONDS
    rig.selector.flush()
    assert len(rig.wire.packets) == 1


def test_a_flywheel_probe_and_a_detection_of_one_slot_go_out_as_a_detection(rig):
    calibrate(rig)
    rig.selector.offer_at(PRIMARY, frame(symbols(14), flags=FRAME_FLAG_FLYWHEEL, missed=1), OFFSET + 3 * FRAME)
    rig.selector.offer_at(SECONDARY, frame(symbols(15)), 3 * FRAME)
    rig.selector.flush()
    (packet,) = rig.wire.packets
    assert packet.flags & FRAME_FLAG_SYNC_DETECTED and not packet.flags & FRAME_FLAG_FLYWHEEL
    assert packet.flags & FRAME_FLAG_DUAL


def test_a_call_head_burst_found_by_both_goes_out_once(rig):
    burst = frame(symbols(16), flags=FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_LOOKBACK, ns=5_000_000_000)
    rig.selector.offer_at(PRIMARY, burst, None)
    rig.selector.offer_at(SECONDARY, frame(symbols(16), flags=FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_LOOKBACK,
                                           ns=5_200_000_000), None)
    assert len(rig.wire.packets) == 1


def test_clock_map_follows_a_rate_difference_and_a_dropped_sample_jump():
    clock = ClockMap(FRAME, RATE)
    ppm = 30e-6
    for k in range(60):                               # a pair every 5 s for 5 minutes
        t = k * 5 * RATE
        clock.add(t, t * (1 + ppm) + OFFSET)
    t = 400 * RATE
    assert clock.to_primary(t) == pytest.approx(t * (1 + ppm) + OFFSET, abs=1.0)
    # The second SDR overflowed and lost 0.2 s: its clock is 1250 samples behind from now on.
    for k in range(diversity.JUMP_PAIRS):
        t = (300 + k) * RATE
        clock.add(t - 1250, t * (1 + ppm) + OFFSET)
    assert clock.resets == 1
    assert clock.to_primary(310 * RATE - 1250) == pytest.approx(310 * RATE * (1 + ppm) + OFFSET, abs=2.0)


def test_one_stray_pair_does_not_move_the_mapping():
    clock = ClockMap(FRAME, RATE)
    for k in range(5):
        clock.add(k * FRAME, k * FRAME + OFFSET)
    clock.add(10 * FRAME, 10 * FRAME + OFFSET + 3 * FRAME)       # e.g. a repeated frame
    assert clock.to_primary(0.0) == pytest.approx(OFFSET)


def test_a_one_chain_receiver_times_its_frames_from_the_batch_clock(rig):
    calibrate(rig)
    correlator = SimpleNamespace(symbols_seen=[1000, 0], last_frame_start=[None, None], fly_next=[None, None])
    clock = BatchClock(2, RATE)
    clock.begin_batch(correlator, [(1000, 50_000.0), None])   # symbol 1000 = input sample 50000
    port = TimedPort(rig.selector, SECONDARY, clock, correlator)
    correlator.last_frame_start[0] = 1192              # 192 symbols later = 500 samples
    port.send(frame(symbols(17)))
    slot = rig.selector.pending[0][0]
    assert slot.time == pytest.approx(rig.selector.clock.to_primary(50_500.0))


def test_symbols_are_timed_from_the_batch_end_less_what_the_filters_still_hold():
    from core.rf.channel_bank import symbol_anchors
    dsp = SimpleNamespace(sps=62500 / 2400, interp=10, backlogs=lambda: np.array([1529 + 40, 40]))
    anchors = symbol_anchors(dsp, [500, 700], [120, 0], 80_000)
    # Last symbol 619; a full FFT block and 40 symbol-sync samples still pending.
    assert anchors[0][0] == 619
    assert anchors[0][1] == pytest.approx(80_000 - (1569 + dsp.sps - 3.5) / 10)
    assert anchors[1] is None                          # no symbols this batch: keep the last anchor


def test_the_second_profile_keeps_its_radio_but_takes_the_first_ones_band(tmp_path):
    from core.rf.backend_config import BackendConfig, ChannelizerConfig, SdrConfig
    from core.rf.diversity import secondary_config
    first = BackendConfig(sdr=SdrConfig(driver="rtlsdr", device_args="serial=00000001", sample_rate=2_000_000,
                                        center_freq=351_331_250),
                          channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128))
    profile = tmp_path / "second.toml"
    profile.write_text('[sdr]\ndriver = "hackrf"\ndevice_args = "serial=abc"\nsample_rate = 2000000\n'
                       'center_freq = 467000000\nfreq_err_offset = 44\n[demod]\nsquelch_threshold = -90\n',
                       encoding="utf-8")
    second = secondary_config(str(profile), first)
    assert (second.sdr.driver, second.sdr.device_args, second.sdr.freq_err_offset) == ("hackrf", "serial=abc", 44)
    assert second.sdr.center_freq == 351_331_250 and second.channelizer == first.channelizer
    assert second.demod.squelch_threshold == -90


def test_the_same_sdr_twice_is_refused(tmp_path):
    from core.rf.backend_config import BackendConfig, SdrConfig
    from core.rf.diversity import secondary_config
    profile = tmp_path / "same.toml"
    profile.write_text('[sdr]\ndriver = "rtlsdr"\ndevice_args = "serial=1"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="same SDR"):
        secondary_config(str(profile), BackendConfig(sdr=SdrConfig(driver="rtlsdr", device_args="serial=1")))
    with pytest.raises(FileNotFoundError):
        secondary_config(str(tmp_path / "missing.toml"), BackendConfig())
