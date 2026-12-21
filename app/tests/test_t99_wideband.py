# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from pathlib import Path
import os
import subprocess
import sys

import pytest
from core.rf.backend_config import (BackendConfig, SdrConfig, apply_band, derive_rates,
                                    channel_chain_capacity, live_band_switchable, resolve_lo_offset)
from core.rf.channel_plan import BANDS_BY_KEY
from core.rf.selected_channel_dsp import frequency_indices


def test_wideband_geometry_and_sparse_bins():
    config = apply_band(BackendConfig(sdr=SdrConfig(driver='hackrf')), 't99')
    rates = derive_rates(config.sdr, config.channelizer)
    band = BANDS_BY_KEY['t99']
    assert config.sdr.sample_rate == 8_000_000
    assert config.sdr.center_freq == 144_959_375
    assert rates.samp_rate_post_resamp1 == 6_400_000
    assert rates.channel_map[:18] == list(range(700, 709)) + list(range(316, 325))
    assert sorted(rates.channel_map) == list(range(1024))
    assert resolve_lo_offset(config.sdr, config.channelizer) == 0
    assert channel_chain_capacity(config) == 18
    assert frequency_indices([c.frequency_hz for c in band.channels], band.center_hz, 18, 6250) == tuple(range(18))
    assert frequency_indices([band.center_hz], band.center_hz, 18, 6250) == ()
    for key in ('351', 't99_142', 't99_146'):
        other = apply_band(config, key)
        assert not live_band_switchable(config, other)
        assert not live_band_switchable(other, config)


def test_rtl_sdr_keeps_split_bands_and_rejects_all18():
    config = BackendConfig()
    for key in ('t99_142', 't99_146'):
        assert apply_band(config, key).channelizer.num_channels == 9
    with pytest.raises(ValueError, match='RTL-SDR'):
        apply_band(config, 't99')


@pytest.mark.parametrize('key', ['t99', 'mlit_k'])
def test_simultaneous_rf_reception(key):
    app = Path(__file__).resolve().parents[1]
    folder = app / 'core/rf/chanbank'
    program = next((p for p in (folder / 'pending/rf_backend.exe', folder / 'rf_backend.exe') if p.is_file()), None)
    if os.name != 'nt' or program is None:
        pytest.skip('native RF executable unavailable')
    run = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('t99_wideband_harness.py')), str(program), key],
                         capture_output=True, text=True, timeout=180)
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-3000:]
    assert 'REPORT ' in run.stdout


@pytest.mark.parametrize('driver,rate', [('rtlsdr', 3_200_000), ('hackrf', 4_000_000)])
def test_mlit_geometry_and_metadata(driver, rate):
    config = apply_band(BackendConfig(sdr=SdrConfig(driver=driver)), 'mlit_k')
    band = BANDS_BY_KEY['mlit_k']
    assert band.count == 305
    assert band.channels[0].frequency_hz == 148_000_000
    assert band.channels[-1].frequency_hz == 149_900_000
    assert config.sdr.sample_rate == rate
    assert config.channelizer.pfb_num_channels == 512
    assert channel_chain_capacity(config) == 305
    assert len(derive_rates(config.sdr, config.channelizer).channel_map) == 512


def test_recording_metadata_preserves_both_t99_groups(tmp_path):
    from core.audio.recordings import channel_frequencies
    profile = tmp_path / 'hackrf.toml'
    profile.write_text('[sdr]\ndriver="hackrf"\n', encoding='utf-8')
    frequencies = channel_frequencies(['--config', str(profile), '--band', 't99'])
    assert frequencies == {str(c.slot_id): c.frequency_hz for c in BANDS_BY_KEY['t99'].channels}


def test_mlit_display_roundtrip(tmp_path):
    import numpy as np
    from core.ui.controller import encode_snapshot
    from core.ui.replay import Cell, Channel, Frame, Trace
    band = BANDS_BY_KEY['mlit_k']
    channels = [Channel(c.slot_id, c.channel_number, c.group, c.frequency_hz) for c in band.channels]
    frame = Frame(0.0, tuple(Cell() for c in channels), np.full(4096, -120, np.float32))
    path = tmp_path / 'mlit.t98ui'
    path.write_bytes(encode_snapshot(channels, frame, band.center_hz, 3_200_000))
    trace = Trace(path)
    assert len(trace.channels) == 305
    assert trace.channels[-1].frequency == 149_900_000
    native_reader = Path(__file__).resolve().parents[2] / 'native_ui/build/native_model_test.exe'
    if native_reader.is_file():
        result = subprocess.run([str(native_reader), str(path), '--validate'], capture_output=True, timeout=15)
        assert result.returncode == 0, result.stderr.decode(errors='replace')
