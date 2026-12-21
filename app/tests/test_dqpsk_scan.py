# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""All-channel π/4-DQPSK watch: spectrum detector, branch scheduler, live flowgraph."""
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.rf.dqpsk_scan as scan  # noqa: E402
from core.rf.dqpsk_scan import ScanScheduler, channel_powers  # noqa: E402

RATE = 800_000.0
OFFSETS = [(index - 5) * 6250.0 for index in range(10)]


def spectrum(loud=(), level=30.0, size=4096):
    """A flat -100 dB spectrum with channels ``loud`` raised by ``level`` dB."""
    db = np.full(size, -100.0)
    bin_hz = RATE / size
    for channel in loud:
        centre = size // 2 + int(round(OFFSETS[channel] / bin_hz))
        db[centre - 10:centre + 11] += level
    return db


def test_channel_powers_read_each_channels_centre():
    powers = channel_powers(spectrum(loud=(2, 7)), RATE, OFFSETS)
    assert powers[2] > -75 and powers[7] > -75
    assert all(powers[index] == pytest.approx(-100) for index in (0, 1, 3, 4, 5, 6, 8, 9))


def powers(*loud):
    values = np.full(10, -100.0)
    values[list(loud)] = -60.0
    return values


def test_a_channel_loud_for_two_frames_without_sync_gets_a_branch():
    scheduler = ScanScheduler(2, 10)
    assert scheduler.update(powers(3), set(), 0.0) == []
    assert scheduler.update(powers(3), set(), 0.1) == [("assign", 0, 3)]
    assert scheduler.update(powers(3), set(), 0.2) == []          # already watched


def test_stdt98_calls_and_fixed_targets_are_not_candidates():
    scheduler = ScanScheduler(2, 10, excluded={4})
    for now in (0.0, 0.1, 0.2):
        assert scheduler.update(powers(3, 4), {3}, now) == []
    scheduler.update(powers(5), set(), 1.0)
    scheduler.update(powers(5), set(), 1.1)
    assert scheduler.branches[0] == 5
    # The channel turns out to carry an STD-T98 call: let it go at once.
    assert scheduler.update(powers(5), {5}, 1.2) == [("release", 0, 5)]


def test_spill_over_beside_a_strong_station_is_not_a_candidate():
    scheduler = ScanScheduler(3, 10)
    values = np.full(10, -100.0)
    values[5] = -50.0                       # the station
    values[[3, 4, 6]] = (-75.0, -65.0, -70.0)   # its spill-over, still 25+ dB above the floor
    values[9] = -80.0                       # a weaker station beyond the neighbour window
    scheduler.update(values, set(), 0.0)
    assert sorted(channel for _, _, channel in scheduler.update(values, set(), 0.1)) == [5, 9]


def test_more_candidates_than_branches_take_the_loudest():
    scheduler = ScanScheduler(2, 10)
    values = powers(1, 5, 9)
    values[5], values[9] = -40.0, -50.0
    scheduler.update(values, set(), 0.0)
    assert scheduler.update(values, set(), 0.1) == [("assign", 0, 5), ("assign", 1, 9)]


def test_unconfirmed_visits_end_and_repeated_failures_block_the_channel():
    scheduler = ScanScheduler(1, 10)
    now = 0.0
    for visit in range(scan.STRIKES):
        scheduler.update(powers(3), set(), now)
        assert scheduler.update(powers(3), set(), now + 0.1) == [("assign", 0, 3)]
        # Quiet after the burst: released after the dwell and idle time.
        assert scheduler.update(powers(), set(), now + scan.MIN_DWELL_SEC) == []
        released = scheduler.update(powers(), set(), now + 0.1 + scan.IDLE_RELEASE_SEC + scan.MIN_DWELL_SEC)
        assert released == [("release", 0, 3)]
        if visit < scan.STRIKES - 1:   # a short wait between failed visits
            assert scheduler.blocked(3, now + 10) and not scheduler.blocked(3, now + 40)
        now += 40
    assert scheduler.blocked(3, now)
    scheduler.update(powers(3), set(), now)
    assert scheduler.update(powers(3), set(), now + 0.1) == []
    assert not scheduler.blocked(3, now + scan.BLOCK_SEC + 1)


def test_a_steady_signal_that_never_confirms_does_not_hold_a_branch():
    scheduler = ScanScheduler(1, 10)
    scheduler.update(powers(3), set(), 0.0)
    scheduler.update(powers(3), set(), 0.1)
    assert scheduler.update(powers(3), set(), 0.1 + scan.MAX_UNCONFIRMED_SEC) == []
    # Released, and not taken again at once: the branch is free for other channels.
    assert scheduler.update(powers(3), set(), 0.2 + scan.MAX_UNCONFIRMED_SEC) == [("release", 0, 3)]
    assert scheduler.update(powers(3, 6), set(), 0.3 + scan.MAX_UNCONFIRMED_SEC) == []   # 6: first loud frame
    assert scheduler.update(powers(3, 6), set(), 0.4 + scan.MAX_UNCONFIRMED_SEC) == [("assign", 0, 6)]


def test_a_confirmed_stream_is_followed_through_gaps_and_resets_strikes():
    scheduler = ScanScheduler(1, 10)
    scheduler._strikes[3] = scan.STRIKES - 1
    scheduler.update(powers(3), set(), 0.0)
    scheduler.update(powers(3), set(), 0.1)
    scheduler.confirmed(0, 1.0)
    # Quiet between bursts, longer than the unconfirmed idle limit.
    assert scheduler.update(powers(), set(), 1.0 + scan.CONFIRMED_HOLD_SEC) == []
    scheduler.confirmed(0, 5.5)
    assert scheduler.update(powers(), set(), 5.5 + scan.CONFIRMED_HOLD_SEC) == []
    assert scheduler.update(powers(), set(), 5.6 + scan.CONFIRMED_HOLD_SEC) == [("release", 0, 3)]
    assert 3 not in scheduler._strikes


def test_a_new_raster_releases_every_branch():
    scheduler = ScanScheduler(2, 10)
    scheduler.update(powers(3, 6), set(), 0.0)
    scheduler.update(powers(3, 6), set(), 0.1)
    assert sorted(scheduler.reset(28)) == [("release", 0, 3), ("release", 1, 6)]
    assert scheduler.branches == [None, None] and scheduler.channel_count == 28


def _endpoint():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


def test_running_flowgraph_finds_confirms_and_releases_a_data_channel(monkeypatch, tmp_path):
    """Real backend flowgraph with a simulated radio; the burst decoder is stubbed to confirm."""
    pytest.importorskip("gnuradio")
    from gnuradio import gr
    import ipc.transport._tcp as tcp_transport
    import ipc.transport.uds_seqpacket as uds_transport
    for name in ("FRAME", "STATUS"):
        endpoint = _endpoint()
        for module in (tcp_transport, uds_transport):
            monkeypatch.setattr(module, f"DEFAULT_MULTI_{name}_SOCKET_PATH", endpoint, raising=False)
    import core.analysis.dqpsk_rtcm as rtcm
    import core.rf.dqpsk_receiver as receiver
    import std_t98_30ch_multi_rf_backend as backend
    from core.rf.backend_config import BackendConfig, ChannelizerConfig, SdrConfig, apply_band
    from core.rf.channel_plan import BANDS_BY_KEY
    from ipc.transport.uds_seqpacket import UdsSeqpacketReceiver

    published = []

    class Recorder:
        def __init__(self, *args, **kwargs):
            pass

        def publish(self, payload_dict=None, **kwargs):
            if payload_dict and "dqpsk" in payload_dict:
                published.append(dict(payload_dict["dqpsk"]))
            return True

        def close(self):
            pass

    monkeypatch.setattr("core.pipeline.runtime_status.StatusPublisher", Recorder)
    monkeypatch.setattr(rtcm, "demodulate", lambda samples: {
        "bits": np.zeros(8, np.uint8), "identities": [{"validated": True, "csm": "200100002"}], "packets": [],
        "crc_failures": 0, "cfo_hz": 0.0, "concentration": 0.5, "phase_rms_deg": 5.0})
    monkeypatch.setattr(scan, "CONFIRMED_HOLD_SEC", 1.0)

    band = BANDS_BY_KEY["465"]
    target = band.channels[7].frequency_hz
    config = apply_band(BackendConfig(sdr=SdrConfig(sample_rate=2_000_000, center_freq=351_331_250, freq_err_offset=0),
                                      channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128)), "465")
    station = {"on": True}

    class FakeRadio(gr.sync_block):
        """A carrier on ``target`` with 4800 symbol/s random-phase bursts (0.3 s every 1 s).

        Like the live station at 351.2625 MHz, whose channel power is flat: the
        carrier stays between bursts, which is what lets the burst gate close.
        """

        def __init__(self, rate):
            gr.sync_block.__init__(self, name="fake_radio", in_sig=None, out_sig=[np.complex64])
            self.rate, self.lo, self.sent, self.started = rate, config.sdr.center_freq, 0, None
            self.rng = np.random.default_rng(5)
            self.symbols = self.rng.integers(0, 4, 4800 * 120)

        def set_frequency(self, _channel, requested_hz):
            self.lo = requested_hz

        def work(self, input_items, output_items):
            now = time.monotonic()
            self.started = self.started or now
            count = min(len(output_items[0]), int((now - self.started) * self.rate) - self.sent)
            if count <= 0:
                time.sleep(0.005)
                return 0
            t = (self.sent + np.arange(count)) / self.rate
            signal = np.zeros(count, np.complex128)
            if station["on"]:
                keyed = (t % 1.0) < 0.3
                phase = keyed * self.symbols[(t * 4800).astype(int) % len(self.symbols)] * np.pi / 2
                signal = 0.3 * np.exp(1j * (2 * np.pi * (target - self.lo) * t + phase))
            noise = 0.002 * (self.rng.standard_normal(count) + 1j * self.rng.standard_normal(count))
            output_items[0][:count] = (signal + noise).astype(np.complex64)
            self.sent += count
            return count

    radio = FakeRadio(config.sdr.sample_rate)
    nothing = lambda *args: None  # noqa: E731
    monkeypatch.setattr(backend, "open_source", lambda _cfg, _lo=0.0: SimpleNamespace(
        is_hackrf=False, has_agc=False, source=radio, set_gain_mode=nothing, set_gain=nothing, set_bias=nothing))
    status = UdsSeqpacketReceiver(uds_transport.resolve_status_socket_path())
    tb = backend.test3(config=config)
    args = SimpleNamespace(dqpsk_rtcm=True, dqpsk_frequencies="", dqpsk_scan=True, dqpsk_scan_branches=2,
                           dqpsk_dir=str(tmp_path / "dqpsk"), dqpsk_no_iq=False, dqpsk_no_save=False)
    branches = receiver.attach(tb, args)
    tb.dqpsk_branches = branches
    assert len(branches) == 2 and tb.dqpsk_scanner is not None

    def wait(condition, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            status.recv(timeout_ms=50)
            if condition():
                return True
        return False

    try:
        tb.start()
        assert wait(lambda: any(s.get("confirmed_bursts", 0) >= 2 for s in published), 8.0), published[-3:]
        confirmed = next(s for s in published if s.get("confirmed_bursts", 0) >= 2)
        assert confirmed["frequency_hz"] == target and confirmed["scan"] and confirmed["burst_csm"] == "200100002"
        assert tb.dqpsk_scanner.scheduler.branches.count(7) == 1

        station["on"] = False   # transmission over: released after the (shortened) hold
        assert wait(lambda: 7 not in tb.dqpsk_scanner.scheduler.branches, 4.0)
        # The visit is closed on the branch's analysis thread; its count carries on.
        assert wait(lambda: tb.dqpsk_scanner.confirmed_total(target) >= 2, 4.0)
        assert any((path / "metadata.json").exists() for path in (tmp_path / "dqpsk").iterdir())

        # A band switch releases the branches and rebuilds the raster.
        station["on"] = True
        assert wait(lambda: 7 in tb.dqpsk_scanner.scheduler.branches, 4.0)
        tb.switch_band(BANDS_BY_KEY["154"].center_hz, 28)
        assert tb.dqpsk_scanner.scheduler.branches == [None, None]
        assert tb.dqpsk_scanner.channel_count == 28
    finally:
        tb.stop()
        tb.wait()
        receiver.close(branches)
        status.close()
