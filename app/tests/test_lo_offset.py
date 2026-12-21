# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""局部発振器の位置 (lo_offset): where the LO goes and the band shifted back."""
import argparse
from dataclasses import replace

import numpy as np
import pytest

from core.rf.backend_config import (BackendConfig, ChannelizerConfig, SdrConfig, add_config_arguments,
                                    apply_cli_overrides, auto_lo_offset, resolve_lo_offset)

FULL = ChannelizerConfig(num_channels=97, pfb_num_channels=128)


def test_hackrf_puts_the_lo_in_the_guard_bins_above_the_top_channel():
    sdr = SdrConfig(driver="hackrf", sample_rate=2_000_000)
    # Top channel +48 (edge 48.5 bins), span 64 bins: the middle is bin 56 = 350 kHz,
    # 7.5 bins (47 kHz) beyond the top channel's edge.
    assert resolve_lo_offset(sdr, FULL) == 350_000.0
    assert auto_lo_offset(sdr, ChannelizerConfig(num_channels=30, pfb_num_channels=48)) == 19 * 6250.0


def test_other_drivers_and_an_explicit_zero_keep_the_lo_at_the_centre():
    assert resolve_lo_offset(SdrConfig(driver="rtlsdr", sample_rate=2_000_000), FULL) == 0.0
    assert resolve_lo_offset(SdrConfig(driver="hackrf", sample_rate=2_000_000, lo_offset=0), FULL) == 0.0
    assert resolve_lo_offset(SdrConfig(driver="uhd", sample_rate=2_000_000, lo_offset=-12_500), FULL) == -12_500.0


def test_no_automatic_offset_without_room():
    hackrf = SdrConfig(driver="hackrf", sample_rate=2_000_000)
    # Every bin used: no guard bins to put the LO in.
    assert auto_lo_offset(hackrf, ChannelizerConfig(num_channels=128, pfb_num_channels=128)) == 0.0
    # The shifted span (350 + 400 kHz) would not fit 0.9 x 800 kHz of a 1.6 MS/s stream.
    assert auto_lo_offset(replace(hackrf, sample_rate=1_600_000), FULL) == 0.0


def test_lo_offset_from_the_command_line():
    parser = argparse.ArgumentParser()
    add_config_arguments(parser)
    config = apply_cli_overrides(BackendConfig(), parser.parse_args(["--lo-offset", "0"]))
    assert config.sdr.lo_offset == 0.0
    assert apply_cli_overrides(BackendConfig(), parser.parse_args([])).sdr.lo_offset is None


def test_the_rotator_moves_a_centre_signal_back_to_0_hz():
    """Tuned 350 kHz high, a signal at the band centre arrives at -350 kHz; after the
    rotator it is at 0 Hz again, and the LO's own DC at +350 kHz."""
    pytest.importorskip("gnuradio")
    from gnuradio import blocks, gr
    from core.rf.lo_offset import connect_shifted
    rate, offset = 2_000_000.0, 350_000.0
    n = np.arange(1 << 15)
    received = (np.exp(-2j * np.pi * offset * n / rate) + 0.5).astype(np.complex64)   # signal + LO leakage (DC)
    tb = gr.top_block()
    source = blocks.vector_source_c(received.tolist(), False)
    sink = blocks.vector_sink_c()
    rotator = connect_shifted(tb, source, sink, offset, rate)
    assert rotator is not None
    tb.run()
    out = np.asarray(sink.data())
    spectrum = np.abs(np.fft.fft(out))
    freqs = np.fft.fftfreq(len(out), 1 / rate)
    peaks = sorted(freqs[np.argsort(spectrum)[-2:]])
    assert peaks[0] == pytest.approx(0.0, abs=100) and peaks[1] == pytest.approx(offset, abs=100)


def test_no_offset_connects_directly():
    calls = []

    class Tb:
        def connect(self, *ends):
            calls.append(ends)

    from core.rf.lo_offset import connect_shifted
    assert connect_shifted(Tb(), "src", "dst", 0.0, 2e6) is None
    assert calls == [(("src", 0), ("dst", 0))]


def test_image_ghosts_fold_about_the_moved_lo(tmp_path, monkeypatch):
    """他chへの混入: an IQ-imbalance image of channel a lands at 2 lo - a (channels from the centre)."""
    pytest.importorskip("gnuradio")
    import core.rf.sync_word_correlator as correlator_mod

    class Silent:
        def __init__(self, *args, **kwargs):
            pass

        def publish(self, *args, **kwargs):
            return False

        def close(self):
            pass

    class Wire(Silent):
        def send(self, payload):
            return True

    monkeypatch.setattr(correlator_mod, "StatusPublisher", Silent)
    block = correlator_mod.SyncWordCorrelator(channel_count=97, error_threshold_ratio=0.13, transport=Wire())
    plan = {"spacing_hz": 6250.0, "center_index": 48, "num_channels": 97, "spur_step_hz": 56250.0}
    block.ghost_plan = dict(plan)
    strong = 48 + 10
    assert block._spur_related(strong, 48 - 10)                  # image about the centre
    block.ghost_plan = dict(plan, lo_channels=2.0)
    assert block._spur_related(strong, 48 - 10 + 4)              # about an LO 2 channels up
    assert not block._spur_related(strong, 48 - 10 + 1)
    block.stop()
