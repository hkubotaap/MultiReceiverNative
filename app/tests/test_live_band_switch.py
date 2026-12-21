# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live receive-band switching: retune the running flowgraph instead of rebuilding it."""
from dataclasses import replace
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.rf.backend_config import (BackendConfig, ChannelizerConfig, SdrConfig, apply_band,  # noqa: E402
                                    channel_chain_capacity, live_band_switchable, with_band_argument)
from core.rf.channel_plan import BANDS_BY_KEY  # noqa: E402
from ipc.message_schema import ControlBandPacket  # noqa: E402

# The user's RTL-SDR profile geometry: 97 channels on a 128-bin PFB at 2 MS/s.
PROFILE = BackendConfig(
    sdr=SdrConfig(sample_rate=2_000_000, center_freq=351_331_250, freq_err_offset=1500),
    channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128))
NARROW = BackendConfig()   # built-in 30 channels on 48 bins


def test_a_wide_profile_builds_chains_for_every_band():
    for key in BANDS_BY_KEY:
        assert channel_chain_capacity(apply_band(PROFILE, key)) == 126
    assert channel_chain_capacity(NARROW) == 30


def test_every_band_of_a_wide_profile_is_reachable_live():
    for start in BANDS_BY_KEY:
        running = apply_band(PROFILE, start)
        assert live_band_switchable(running, PROFILE)
        for target in BANDS_BY_KEY:
            assert live_band_switchable(running, apply_band(PROFILE, target)), (start, target)


def test_other_geometry_or_settings_need_a_restart():
    running = apply_band(PROFILE, "351")
    # 48 bins stay on the 154 MHz band (28 <= 48): another channelizer rate.
    assert not live_band_switchable(apply_band(NARROW, "467"), apply_band(NARROW, "154"))
    assert not live_band_switchable(running, replace(running, sdr=replace(running.sdr, sample_rate=2_400_000)))
    assert not live_band_switchable(running, replace(running, sdr=replace(running.sdr, tuner_gain=10)))
    # More channels than the chains that were built.
    assert not live_band_switchable(NARROW, replace(NARROW, channelizer=replace(NARROW.channelizer, num_channels=31)))


def test_band_argument_is_replaced_or_removed():
    args = ["--config", "p.toml", "--band", "351", "--squelch", "-100", "--band=467"]
    assert with_band_argument(args, "154") == ["--config", "p.toml", "--squelch", "-100", "--band", "154"]
    assert with_band_argument(args, None) == ["--config", "p.toml", "--squelch", "-100"]


def test_band_packet_round_trip_and_validation():
    packet = ControlBandPacket.decode(ControlBandPacket(154_531_250.0, 28).encode())
    assert (packet.center_hz, packet.num_channels) == (154_531_250.0, 28)
    for center, count in ((0.0, 10), (float("nan"), 10), (467e6, 0)):
        with pytest.raises(ValueError):
            ControlBandPacket(center, count).encode()
    with pytest.raises(ValueError):
        ControlBandPacket.decode(b"\x01\x00\x0d\x00")


class _SilentPublisher:
    def __init__(self, *args, **kwargs):
        pass

    def publish(self, *args, **kwargs):
        return False

    def close(self):
        pass


def test_correlator_reset_forgets_frames_and_drops_old_band_symbols(tmp_path, monkeypatch):
    pytest.importorskip("gnuradio")
    import core.rf.sync_word_correlator as correlator_mod
    monkeypatch.setattr(correlator_mod, "StatusPublisher", _SilentPublisher)
    block = correlator_mod.SyncWordCorrelator(channel_count=2, error_threshold_ratio=0.2,
                                              socket_path=str(tmp_path / "frame.sock"))
    block.consume = lambda *args: None
    try:
        half_frame = np.concatenate((block.sync_word, np.ones(50, np.float32)))
        block.general_work([half_frame, np.zeros(60, np.float32)], [])
        assert block.collecting[0] and block.sync_detect_count[0] == 1

        block.request_reset()
        clock = [1000.0]
        monkeypatch.setattr(correlator_mod, "time", SimpleNamespace(monotonic=lambda: clock[0],
                                                                    monotonic_ns=time.monotonic_ns))
        block.general_work([half_frame, half_frame], [])
        assert not any(block.collecting)
        assert block.sync_detect_count == [1, 0]          # dropped while settling
        clock[0] += correlator_mod.BAND_SWITCH_SETTLE_SECONDS
        block.general_work([half_frame, half_frame], [])
        assert block.sync_detect_count == [2, 1]
    finally:
        block.stop()


def test_freq_monitor_measures_the_new_raster_afresh():
    pytest.importorskip("gnuradio")
    from core.rf.freq_error import make_monitor
    correlator = SimpleNamespace(sync_detect_count=[0] * 97, last_detect_at=[0.0] * 97)
    monitor = make_monitor(800_000, 6250, 97, correlator, _SilentPublisher(), 1500.0)
    monitor.tracker.add(5, 30.0, 0.0)
    monitor.switch_band(10, 1995.0)
    monitor.work([np.zeros(16, np.complex64)], [])
    assert monitor.num_channels == 10
    assert monitor.corrector.applied_hz == 1995.0
    assert monitor.tracker.summary(1.0, 1995.0) is None


def test_dqpsk_branches_pause_away_from_their_band():
    from core.rf.dqpsk_receiver import retune
    sinks = [SimpleNamespace(center=351_331_250.0, paused=False) for _ in range(2)]
    branches = [(None, None, sink) for sink in sinks]
    retune(branches, 467_200_000.0)
    assert all(sink.paused for sink in sinks)
    retune(branches, 351_331_250.0)
    assert not any(sink.paused for sink in sinks)


def _endpoint():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


@pytest.mark.parametrize("lo_offset", [0.0, 350_000.0])
def test_running_flowgraph_switches_band_and_routes_channels(monkeypatch, lo_offset):
    """Real flowgraph, simulated radio whose crystal is off by a fixed ppm.

    With ``lo_offset`` the radio is tuned that far above the band centre (局部発振器の
    位置) and the backend shifts the band back: stations still land on their channels."""
    pytest.importorskip("gnuradio")
    from gnuradio import blocks, gr
    import ipc.transport._tcp as tcp_transport
    import ipc.transport.uds_seqpacket as uds_transport
    # Private ports: the defaults are read at import and may belong to a live stack.
    private = {name: _endpoint() for name in ("FRAME", "STATUS")}
    for name, endpoint in private.items():
        for module in (tcp_transport, uds_transport):
            monkeypatch.setattr(module, f"DEFAULT_MULTI_{name}_SOCKET_PATH", endpoint, raising=False)
    assert uds_transport.resolve_frame_socket_path() == private["FRAME"]
    assert uds_transport.resolve_status_socket_path() == private["STATUS"]
    import std_t98_30ch_multi_rf_backend as backend
    from ipc.transport.uds_seqpacket import UdsSeqpacketReceiver

    ppm = 1500 / PROFILE.sdr.center_freq   # the profile's calibration is exact
    station = {"hz": 0.0}

    class FakeRadio(gr.sync_block):
        """A tone at station["hz"] plus noise, paced to the sample rate."""

        def __init__(self, rate):
            gr.sync_block.__init__(self, name="fake_radio", in_sig=None, out_sig=[np.complex64])
            self.rate, self.lo, self.phase, self.sent = rate, 0.0, 0.0, 0
            self.started = None
            self.tuned = []
            self.rng = np.random.default_rng(1)

        def set_frequency(self, _channel, requested_hz):
            self.tuned.append(requested_hz)
            self.lo = requested_hz / (1 + ppm)   # what the LO really lands on

        def work(self, input_items, output_items):
            now = time.monotonic()
            self.started = self.started or now
            count = min(len(output_items[0]), int((now - self.started) * self.rate) - self.sent)
            if count <= 0:
                time.sleep(0.005)
                return 0
            step = 2 * np.pi * (station["hz"] - self.lo) / self.rate
            tone = 0.3 * np.exp(1j * (self.phase + step * np.arange(count)))
            self.phase = (self.phase + step * count) % (2 * np.pi)
            noise = 0.003 * (self.rng.standard_normal(count) + 1j * self.rng.standard_normal(count))
            output_items[0][:count] = (tone + noise).astype(np.complex64)
            self.sent += count
            return count

    config = apply_band(PROFILE, "465")
    config = replace(config, sdr=replace(config.sdr, lo_offset=lo_offset))
    radio = FakeRadio(config.sdr.sample_rate)
    nothing = lambda *args: None  # noqa: E731

    def open_source(cfg, lo_offset_hz=0.0):
        radio.set_frequency(0, cfg.tuned_freq() + lo_offset_hz)
        return SimpleNamespace(is_hackrf=False, has_agc=False, source=radio, set_gain_mode=nothing,
                               set_gain=nothing, set_bias=nothing)

    monkeypatch.setattr(backend, "open_source", open_source)
    status = UdsSeqpacketReceiver(private["STATUS"])
    tb = backend.test3(config=config)
    sinks = [blocks.vector_sink_c() for _ in range(tb.chain_count)]
    for gate, sink in zip(tb.channel_gate, sinks):
        tb.connect(gate, sink)

    unknown = []

    def strongest(seconds):
        from ipc.message_schema import StatusPacket
        for sink in sinks:
            sink.reset()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            payload = status.recv(timeout_ms=50)
            if payload:
                state = StatusPacket.decode(payload).to_dict()
                if "unknown_signals" in state:
                    unknown.append(state["unknown_signals"])
        powers = [float(np.mean(np.abs(np.asarray(sink.data())) ** 2)) if len(sink.data()) else None
                  for sink in sinks]
        fed = [index for index, power in enumerate(powers) if power is not None]
        return max(fed, key=lambda index: powers[index]), fed

    assert tb.chain_count == 97
    try:
        tb.start()
        station["hz"] = BANDS_BY_KEY["465"].channels[2].frequency_hz
        loudest, fed = strongest(1.5)
        assert (loudest, fed) == (2, list(range(10)))
        # A plain carrier has no STD-T98 sync: the waterfall marks it "?" (channel id 3).
        assert unknown and list(unknown[-1]) == ["3"]

        tb.switch_band(BANDS_BY_KEY["154"].center_hz, 28)
        station["hz"] = BANDS_BY_KEY["154"].channels[19].frequency_hz
        time.sleep(0.3)   # samples already past the gates
        loudest, fed = strongest(1.5)
        assert (loudest, fed) == (19, list(range(28)))
        assert list(unknown[-1]) == ["20"]      # follows the new raster
        # The calibration stayed 1500 Hz at 351.33125 MHz, i.e. the same ppm.
        assert radio.tuned[-1] == pytest.approx(BANDS_BY_KEY["154"].center_hz * (1 + ppm) + lo_offset, abs=0.01)
        assert tb.lo_offset == lo_offset
        assert tb.spectrum_tap.center_hz == BANDS_BY_KEY["154"].center_hz
        assert sum(tb.sync_word_corr.symbols_seen[28:]) == 0
    finally:
        tb.stop()
        tb.wait()
        status.close()
