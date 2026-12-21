# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The SDR as a flowgraph source (core/rf/sdr_source.py): the ring block, the gain / bias setters and
the order open_source configures a radio in, on the synthetic device and a recording stand-in."""
import numpy as np
import pytest

pytest.importorskip("gnuradio.gr")

from gnuradio import blocks, gr  # noqa: E402

from core.rf import sdr_device, sdr_overflow, sdr_source  # noqa: E402
from core.rf.backend_config import SdrConfig  # noqa: E402
from core.rf.hackrf_gain import HackRFGains  # noqa: E402


class FakeDevice:
    """Records what open_source and the setters do; answers like a radio that accepts everything."""
    instances = []

    def __init__(self, driver, serial="", index=0, buf_len=0, buf_num=0):
        self.driver, self.serial, self.index, self.buf = driver, serial, index, (buf_len, buf_num)
        self.calls = []
        self.rate = 0.0
        self.stages = [16, 16, False]
        self.bias_ok = True
        self.rounded_rate = None
        self.closed = False
        FakeDevice.instances.append(self)

    def set_sample_rate(self, rate):
        self.calls.append(("rate", rate))
        self.rate = self.rounded_rate or rate

    @property
    def sample_rate(self):
        return self.rate

    def set_bandwidth(self, hz): self.calls.append(("bandwidth", hz)); return hz
    def set_frequency(self, hz): self.calls.append(("freq", hz))
    def set_freq_correction(self, ppm): self.calls.append(("ppm", ppm)); return True
    def set_bias(self, on): self.calls.append(("bias", on)); return self.bias_ok
    def set_gain_mode(self, agc): self.calls.append(("agc", agc))
    def set_tuner_gain(self, db): self.calls.append(("gain", db))
    def tuner_gain(self): return 33.5

    def set_hackrf_stage(self, name, value):
        self.calls.append((name, value))
        self.stages[{"lna": 0, "vga": 1, "amp": 2}[name]] = bool(value) if name == "amp" else value

    def hackrf_stages(self): return self.stages[0], self.stages[1], self.stages[2]
    def overflow_count(self): return 7
    def close(self): self.closed = True


@pytest.fixture
def fake(monkeypatch):
    FakeDevice.instances.clear()
    monkeypatch.setattr(sdr_device, "Device", FakeDevice)
    yield FakeDevice
    sdr_overflow.use_counter(None)


def rtl_config(**changes):
    return SdrConfig(driver="rtlsdr", sample_rate=2_000_000.0, center_freq=351_331_250.0, freq_err_offset=0.0,
                     device_args="serial=00000001", tuner_gain=44.0, agc=False, **changes)


# --- the flowgraph block ---------------------------------------------------------------------------
def test_the_block_streams_the_ring_into_a_flowgraph():
    pytest.importorskip("numpy")
    if not sdr_device.available():
        pytest.skip("sdrio.dll not built")
    with sdr_device.Device("test") as device:
        device.set_sample_rate(2_000_000)
        source = sdr_source.RingSource(device)
        head, sink = blocks.head(gr.sizeof_gr_complex, 300_000), blocks.vector_sink_c()
        tb = gr.top_block()
        tb.connect(source, head, sink)
        tb.run()
        data = np.array(sink.data(), dtype=np.complex64)
    assert len(data) == 300_000 and source.failure is None
    block = data[:65536]
    tone = np.fft.fftfreq(65536, 1 / 2e6)[np.argmax(np.abs(np.fft.fft(block)))]
    assert abs(tone - 100_000) < 100


def test_a_failing_radio_ends_the_flowgraph_and_leaves_the_reason(capsys):
    if not sdr_device.available():
        pytest.skip("sdrio.dll not built")
    with sdr_device.Device("test") as device:
        device.set_sample_rate(2_000_000)
        device.fail_after(0.2)
        source = sdr_source.RingSource(device)
        tb = gr.top_block()
        tb.connect(source, blocks.null_sink(gr.sizeof_gr_complex))
        tb.run()                                # returns because the source reported it is done
        assert source.failure == "test device failure"
    assert "SDR stopped: test device failure" in capsys.readouterr().err


# --- the setters ------------------------------------------------------------------------------------
def test_rtl_sdr_agc_holds_manual_gain_back_until_it_is_switched_off(fake):
    configured = sdr_source.ConfiguredSource(fake("rtlsdr"), "rtlsdr")
    configured.set_gain_mode(0, True)
    configured.set_gain(0, 44.0)               # tuner AGC on: no manual write
    assert configured.device.calls == [("agc", True)]
    configured.set_gain_mode(0, False)         # off: the remembered gain is written
    configured.set_gain(0, 30.0)
    assert configured.device.calls == [("agc", True), ("agc", False), ("gain", 44.0), ("gain", 30.0)]
    assert configured.has_agc and configured.read_gain() == 33.5 and not configured.is_hackrf


def test_hackrf_has_no_agc_and_reads_its_gain_stages(fake):
    configured = sdr_source.ConfiguredSource(fake("hackrf"), "hackrf")
    configured.set_gain_mode(0, True)           # nothing to switch
    assert configured.device.calls == [] and not configured.has_agc and configured.read_gain() is None
    assert configured.read_hackrf_gains() == HackRFGains(16, 16, False)


def test_hackrf_gain_changes_lower_first_with_amp_off_first_and_on_last(fake):
    device = fake("hackrf")
    device.stages = [40, 40, True]
    configured = sdr_source.ConfiguredSource(device, "hackrf")
    configured.set_hackrf_gains(0, HackRFGains(16, 20, False))             # all lower: AMP, VGA, LNA
    assert device.calls == [("amp", 0), ("vga", 20), ("lna", 16)]
    device.calls.clear()
    configured.set_hackrf_gains(0, HackRFGains(40, 20, True))              # all higher: LNA, then AMP last
    assert device.calls == [("lna", 40), ("amp", 1)]
    assert configured.hackrf_gains == HackRFGains(40, 20, True) and configured._gain_value == 71.0
    device.calls.clear()
    configured.set_hackrf_gains(0, HackRFGains(24, 20, True))              # unchanged stages are not written
    assert device.calls == [("lna", 24)]
    with pytest.raises(ValueError):
        sdr_source.ConfiguredSource(fake("rtlsdr"), "rtlsdr").set_hackrf_gains(0, HackRFGains())


def test_total_gain_requests_on_hackrf_are_spread_over_the_stages(fake):
    configured = sdr_source.ConfiguredSource(fake("hackrf"), "hackrf")
    configured.set_gain(0, 80.0)
    assert configured.hackrf_gains == HackRFGains.from_total(80.0)


def test_bias_tee_warns_only_when_wanted_and_missing(fake, capsys):
    device = fake("rtlsdr")
    configured = sdr_source.ConfiguredSource(device, "rtlsdr")
    configured.set_bias(True)
    assert capsys.readouterr().err == ""
    device.bias_ok = False
    configured.set_bias(False)
    assert capsys.readouterr().err == ""
    configured.set_bias(True)
    assert "no bias-tee setting" in capsys.readouterr().err


# --- open_source ------------------------------------------------------------------------------------
def test_open_source_configures_an_rtl_sdr_in_order(fake):
    configured = sdr_source.open_source(rtl_config(freq_correction=2.0, bias_tee=True), lo_offset_hz=0.0)
    device = fake.instances[-1]
    assert (device.driver, device.serial, device.index, device.buf) == ("rtlsdr", "00000001", 0, (16384, 0))
    assert device.calls == [("rate", 2_000_000.0), ("freq", 351_331_250.0), ("ppm", 2.0), ("bias", True),
                            ("agc", False), ("gain", 44.0), ("gain", 44.0)]
    assert configured.source.device is device and not device.closed
    assert sdr_overflow.overflow_count() == 7              # the 処理状況モニタ counts this device's ring


def test_the_lo_offset_moves_the_tuned_frequency_and_a_bandwidth_is_applied_when_set(fake):
    sdr_source.open_source(rtl_config(bandwidth=1_750_000.0), lo_offset_hz=250_000.0)
    calls = fake.instances[-1].calls
    assert ("bandwidth", 1_750_000.0) in calls and ("freq", 351_581_250.0) in calls
    assert calls.index(("rate", 2_000_000.0)) < calls.index(("bandwidth", 1_750_000.0)) < calls.index(("freq", 351_581_250.0))


def test_open_source_sets_hackrf_stages_and_matches_the_analog_bandwidth_to_the_rate(fake):
    cfg = SdrConfig(driver="hackrf", sample_rate=2_000_000.0, center_freq=351_331_250.0, freq_err_offset=44.0,
                    lna_gain=40, vga_gain=62, amp=False, antenna="TX/RX")
    configured = sdr_source.open_source(cfg)
    device = fake.instances[-1]
    assert ("bandwidth", 2_000_000.0) in device.calls and ("freq", 351_331_294.0) in device.calls
    assert configured.hackrf_gains == HackRFGains(40, 62, False) and configured.is_hackrf


def test_open_source_refuses_what_the_radio_cannot_do_and_lets_go_of_it(fake):
    with pytest.raises(ValueError, match="cannot sample at 500000 Hz"):
        sdr_source.open_source(SdrConfig(driver="rtlsdr", sample_rate=500_000.0))
    assert fake.instances[-1].closed
    with pytest.raises(ValueError, match="Antenna 'RX2' is not available.*\\['RX'\\]"):
        sdr_source.open_source(rtl_config(antenna="RX2"))
    rounding = pytest.raises(ValueError, match="Device serves 1999000 Hz, not the requested 2000000 Hz")
    original = FakeDevice.set_sample_rate

    def rounds(self, rate):
        original(self, rate)
        self.rate = 1_999_000.0

    FakeDevice.set_sample_rate = rounds
    try:
        with rounding:
            sdr_source.open_source(rtl_config())
    finally:
        FakeDevice.set_sample_rate = original
    assert fake.instances[-1].closed


def test_other_drivers_are_refused(fake):
    with pytest.raises(ValueError, match="'uhd' is not supported: this receiver drives rtlsdr and hackrf only"):
        sdr_source.open_source(SdrConfig(driver="uhd"))


def test_a_radio_that_cannot_be_opened_names_what_was_asked_for(monkeypatch):
    def refuse(*args, **kwargs):
        raise sdr_device.SdrError("rtlsdr_open failed (-3)")
    monkeypatch.setattr(sdr_device, "Device", refuse)
    with pytest.raises(RuntimeError, match="Cannot open SDR 'driver=rtlsdr,serial=00000001'.*rtlsdr_open failed"):
        sdr_source.open_source(rtl_config())


def test_device_arguments_pick_a_unit_by_serial_or_index(capsys):
    assert sdr_source._device_selection("serial=00000001") == ("00000001", 0)
    assert sdr_source._device_selection("index=2") == ("", 2)
    assert sdr_source._device_selection("") == ("", 0)
    assert sdr_source._device_selection("serial=abc,type=b200") == ("abc", 0)       # type= is not a selector
    assert capsys.readouterr().err == ""
    assert sdr_source._device_selection("serial=abc,antenna=Z") == ("abc", 0)
    assert "'antenna=Z' is not used" in capsys.readouterr().err


def test_stream_arguments_set_the_usb_transfer_size_and_count():
    assert sdr_source._buffer_arguments("bufflen=16384") == (16384, 0)
    assert sdr_source._buffer_arguments("bufflen=65536,asyncBuffs=32") == (65536, 32)
    assert sdr_source._buffer_arguments("") == (0, 0)
    assert SdrConfig(driver="rtlsdr").resolved_stream_args() == "bufflen=16384"      # the long-standing default


# --- the whole receiver on the ring ---------------------------------------------------------------
SYNC = [-3, 1, -3, 3, -3, -3, 3, 3, -1, 3]
CHANNEL_ID = 60


@pytest.fixture
def backend(monkeypatch):
    import socket

    import ipc.transport._tcp as tcp_transport
    import ipc.transport.uds_seqpacket as uds_transport
    for name in ("FRAME", "STATUS"):   # private ports: the defaults may belong to a live stack
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            endpoint = f"127.0.0.1:{probe.getsockname()[1]}"
        for module in (tcp_transport, uds_transport):
            monkeypatch.setattr(module, f"DEFAULT_MULTI_{name}_SOCKET_PATH", endpoint, raising=False)
    import std_t98_30ch_multi_rf_backend as module
    return module


def _station_iq(config, seconds, lo_offset=0.0, index=CHANNEL_ID - 1, channels=None):
    """One 4FSK station sending frames on channel ``index`` of a ``channels`` wide raster (the config's by
    default), as the SDR delivers it (at its own sample rate; tuned ``lo_offset`` above the band centre,
    so the band sits that far below the IQ's centre)."""
    rate = config.sdr.sample_rate
    spacing = config.channelizer.channel_spacing
    offset = (index - (channels or config.channelizer.num_channels) // 2) * spacing - lo_offset
    rng = np.random.default_rng(5)
    frames = int(seconds * 2400 / 192) + 1
    symbols = np.concatenate([np.concatenate((SYNC, rng.choice([-3, -1, 1, 3], 192 - len(SYNC))))
                              for _ in range(frames)]).astype(float)
    up = 64
    fine = np.repeat(symbols, up)
    kernel = np.hanning(up)
    fine = np.convolve(fine, kernel / kernel.sum(), mode="same") * 315.0 + offset
    phase = 2 * np.pi * np.cumsum(fine) / (2400 * up)
    t = np.arange(int(seconds * rate)) / rate
    iq = 0.3 * np.exp(1j * np.interp(t, np.arange(len(phase)) / (2400 * up), phase))
    iq += 0.003 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    return iq.astype(np.complex64)


def _radio_that_is_fed_by_the_test(monkeypatch):
    """open_source's Device is a silent test device: nothing streams until the test pushes samples."""
    real = sdr_device.Device
    opened = []

    def silent(driver, serial="", index=0, buf_len=0, buf_num=0):
        device = real("test", "silent")
        opened.append(device)
        return device

    monkeypatch.setattr(sdr_device, "Device", silent)
    return opened


def _feed(device, iq, stop, chunk=16384):
    """Push the samples at the radio's real-time rate, as a USB stream would deliver them."""
    import time
    interval = chunk / device.sample_rate
    started = time.monotonic()
    for number, at in enumerate(range(0, len(iq), chunk)):
        delay = started + number * interval - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        if stop.is_set():
            return
        device.push(np.ascontiguousarray(iq[at:at + chunk]).view(np.float32), "f32")


def _receiver(backend, monkeypatch, seconds, c_frontend=False, lo_offset=0.0):
    from dataclasses import replace

    from core.rf.backend_config import BackendConfig, apply_band
    config = apply_band(BackendConfig(), "351")
    config = replace(config, sdr=replace(config.sdr, sample_rate=2_000_000.0, freq_err_offset=0.0, agc=False,
                                         lo_offset=lo_offset))
    opened = _radio_that_is_fed_by_the_test(monkeypatch)
    tb = backend.test3(config=config, c_chanbank=True, c_frontend=c_frontend)
    return tb, opened[0], _station_iq(config, seconds, lo_offset)


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
def test_frames_come_through_the_whole_receiver_from_the_ring(backend, monkeypatch):
    import threading
    import time

    from ipc.message_schema import FRAME_FLAG_SYNC_DETECTED, FramePacket
    tb, device, iq = _receiver(backend, monkeypatch, 3.0)
    assert isinstance(tb._source.source, sdr_source.RingSource) and tb.soapy_source_0 is tb._source.source
    frames, stop = [], threading.Event()
    tb.sync_word_corr.transport.send = lambda payload: frames.append(FramePacket.decode(payload)) or True
    feeder = threading.Thread(target=_feed, args=(device, iq, stop), daemon=True)
    tb.start()
    feeder.start()
    try:
        feeder.join(timeout=15)
        time.sleep(1.0)                      # what is still in the flowgraph's buffers
    finally:
        stop.set()
        tb.stop()
        tb.wait()
    found = [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]
    assert {f.channel_id for f in found} == {CHANNEL_ID}
    assert len(found) >= 20                  # ~37 frames in 3 s, minus the filters' settling time
    assert sdr_overflow.overflow_count() == 0 and tb._source.source.failure is None
    device.close()
    sdr_overflow.use_counter(None)


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
def test_frames_come_through_the_c_front_end_with_the_lo_offset_from_the_ring(backend, monkeypatch):
    import threading
    import time

    from core.rf import frontend
    if not frontend.available():
        pytest.skip("chanbank.dll without the front end")
    from ipc.message_schema import FRAME_FLAG_SYNC_DETECTED, FramePacket
    tb, device, iq = _receiver(backend, monkeypatch, 3.0, c_frontend=True, lo_offset=350_000.0)
    assert tb.c_frontend and tb.lo_offset == 350_000.0 and tb.pfb_channelizer_ccf_0 is None
    frames, stop = [], threading.Event()
    tb.sync_word_corr.transport.send = lambda payload: frames.append(FramePacket.decode(payload)) or True
    feeder = threading.Thread(target=_feed, args=(device, iq, stop), daemon=True)
    tb.start()
    feeder.start()
    try:
        feeder.join(timeout=15)
        time.sleep(1.0)
    finally:
        stop.set()
        tb.stop()
        tb.wait()
    found = [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]
    assert {f.channel_id for f in found} == {CHANNEL_ID}     # the rotator moved the band back to the raster
    assert len(found) >= 20
    assert tb.spectrum_tap.processed > 1_000_000             # the corrected stream (port 0) reached its readers
    assert sdr_overflow.overflow_count() == 0
    device.close()
    sdr_overflow.use_counter(None)


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
def test_a_live_band_switch_remaps_the_c_front_ends_channels(backend, monkeypatch):
    import threading
    import time

    from core.rf import frontend
    if not frontend.available():
        pytest.skip("chanbank.dll without the front end")
    from core.rf.channel_plan import BANDS_BY_KEY
    from ipc.message_schema import FRAME_FLAG_SYNC_DETECTED, FramePacket
    tb, device, first = _receiver(backend, monkeypatch, 3.0, c_frontend=True, lo_offset=350_000.0)
    frames, stop = [], threading.Event()
    tb.sync_word_corr.transport.send = lambda payload: frames.append(FramePacket.decode(payload)) or True
    tb.start()
    try:
        feeder = threading.Thread(target=_feed, args=(device, first, stop), daemon=True)
        feeder.start()
        feeder.join(timeout=15)
        time.sleep(1.0)
        before = [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]
        assert {f.channel_id for f in before} == {CHANNEL_ID}
        # Another band, 28 channels: a station on its channel 20 (index 19) must come out there.
        tb.switch_band(BANDS_BY_KEY["154"].center_hz, 28)
        time.sleep(1.0)                                         # the correlator settles after a band switch
        frames.clear()
        second = _station_iq(tb.config, 3.0, lo_offset=tb.lo_offset, index=19, channels=28)
        feeder = threading.Thread(target=_feed, args=(device, second, stop), daemon=True)
        feeder.start()
        feeder.join(timeout=15)
        time.sleep(1.0)
    finally:
        stop.set()
        tb.stop()
        tb.wait()
    after = [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]
    assert {f.channel_id for f in after} == {20}, {f.channel_id for f in after}
    assert len(after) >= 15
    device.close()
    sdr_overflow.use_counter(None)


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
@pytest.mark.parametrize("reader_seconds", [0.0005, 0.02])
def test_the_c_front_end_does_not_spin_when_a_reader_of_its_output_is_slow(reader_seconds):
    """With little room in its output the block used to return 0 and be called again at once:
    thousands of calls a second, a core of CPU (seen live, 2026-11-14). One batch of room or no call."""
    import time

    from core.rf import frontend
    if not frontend.available():
        pytest.skip("chanbank.dll without the front end")
    from core.rf.frontend_block import FrontEndBlock
    from test_frontend_native import Setup

    class SlowReader(gr.sync_block):
        def __init__(self):
            gr.sync_block.__init__(self, name="slow_reader", in_sig=[np.complex64], out_sig=None)

        def work(self, input_items, output_items):
            time.sleep(reader_seconds)
            return len(input_items[0])

    setup = Setup(2, 5)
    calls = {"all": 0, "idle": 0}
    with sdr_device.Device("test") as device:
        device.set_sample_rate(2_000_000)
        source = sdr_source.RingSource(device)
        block = FrontEndBlock(128, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc, setup.map[:97],
                              2_000_000.0)
        source.set_min_output_buffer(2 * block.batch_in + 4096)      # as the backend's _batch_wideband does
        work = block.general_work

        def counting(input_items, output_items):
            calls["all"] += 1
            produced = work(input_items, output_items)
            calls["idle"] += produced == 0
            return produced

        block.general_work = counting
        tb = gr.top_block()
        reader, pre_sink = SlowReader(), blocks.null_sink(gr.sizeof_gr_complex)     # kept alive: the graph does not own them
        tb.connect(source, block)
        tb.connect((block, 0), reader)
        tb.connect((block, 1), pre_sink)
        started = time.perf_counter()
        tb.start()
        time.sleep(3.0)
        tb.stop()
        tb.wait()
        seconds = time.perf_counter() - started
    assert calls["all"] >= 10                                       # it works ...
    assert calls["all"] / seconds < 60 and calls["idle"] <= 2       # ... about once per 50 ms batch, never idle


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
def test_an_unplugged_radio_ends_the_flowgraph_with_the_reason(backend, monkeypatch):
    import threading
    import time
    tb, device, _iq = _receiver(backend, monkeypatch, 0.5)
    runner = threading.Thread(target=tb.run, daemon=True)
    runner.start()
    time.sleep(0.5)
    assert runner.is_alive()
    device.fail_now()
    runner.join(timeout=10)
    assert not runner.is_alive()             # the flowgraph finished by itself
    assert tb._source.source.failure == "test device failure"
    device.close()
    sdr_overflow.use_counter(None)


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
def test_the_block_reports_the_ring_backlog_while_timing_is_on(monkeypatch):
    from core.pipeline import stall_probe
    monkeypatch.setattr(stall_probe, "ENABLED", True)
    stall_probe._extra.clear()
    with sdr_device.Device("test", "silent") as device:
        device.set_sample_rate(2_000_000)
        device.push(np.zeros(2 * 40_000, np.float32), "f32")            # 40 000 samples = 20 ms behind
        source = sdr_source.RingSource(device)
        out = np.empty(8192, np.complex64)
        assert source.work([], [out]) == 8192                            # 31 808 samples still waiting
    assert abs(stall_probe._extra["sdr_ring_ms"] - 1000.0 * 31_808 / 2_000_000) < 1e-6
    assert stall_probe._extra["sdr_overflows"] == 0
    stall_probe._extra.clear()


@pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")
def test_the_c_front_end_reads_the_radio_itself():
    """Source mode (radio=RingSource): no reader block; the front end's output is the samples' own."""
    import threading
    import time

    from core.rf import frontend
    if not frontend.available():
        pytest.skip("chanbank.dll without the front end")
    from core.rf.frontend_block import FrontEndBlock
    from test_frontend_native import Setup

    setup = Setup(2, 5)
    rng = np.random.default_rng(7)
    iq = (0.3 * np.exp(1j * np.cumsum(rng.normal(0, 0.3, 600_000))) + 0.01 * rng.standard_normal(600_000)).astype(np.complex64)
    reference = frontend.FrontEnd(128, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc, setup.map[:97])
    pre, cor = np.empty(300_000, np.complex64), np.empty(300_000, np.complex64)
    grid = np.empty((97, reference.max_steps(300_000)), np.complex64)
    expected, _steps = reference.process(iq, pre, cor, grid)
    with sdr_device.Device("test", "silent") as device:
        device.set_sample_rate(2_000_000)
        radio = sdr_source.RingSource(device)
        block = FrontEndBlock(128, setup.pfb_taps, 2, 5, setup.resampler_taps, setup.phase_inc, setup.map[:97],
                              2_000_000.0, radio=radio)
        assert block.radio is radio and block.input_signature().max_streams() == 0
        tb = gr.top_block()
        corrected, resampled = blocks.vector_sink_c(), blocks.vector_sink_c()
        tb.connect((block, 0), corrected)
        tb.connect((block, 1), resampled)
        stop = threading.Event()
        tb.start()
        _feed(device, iq, stop)
        deadline = time.monotonic() + 10
        while len(resampled.data()) < expected - 400 and time.monotonic() < deadline:
            time.sleep(0.05)
        tb.stop()
        tb.wait()
    got_pre = np.asarray(resampled.data(), np.complex64)
    got_cor = np.asarray(corrected.data(), np.complex64)
    assert len(got_pre) >= expected - 400 and len(got_cor) == len(got_pre)
    assert got_pre.tobytes() == pre[:len(got_pre)].tobytes()      # chunking never changes the samples
    assert got_cor.tobytes() == cor[:len(got_cor)].tobytes()
