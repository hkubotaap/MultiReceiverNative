# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import importlib.util
import math
from pathlib import Path
import struct
import subprocess

import numpy as np
import pytest

from core.pipeline.multi_stack_dashboard import ChannelView
from core.ui.replay import (CELL, HEADER, META, Channel, Cell, Frame, Trace, write_trace, frame_from_aggregator,
                            cell_from_channel, VOICE, CONTROL, KEY, IDLE)

ROOT = Path(__file__).resolve().parents[2]
NATIVE_VALIDATOR = ROOT / 'native_ui/build/native_model_test.exe'


@pytest.fixture
def trace_file(tmp_path):
    path = tmp_path / 'example.t98ui'
    channels = [Channel(28, 1, '3R', 351200000.)]
    frames = [Frame(0., (Cell(True, False, KEY, True, 81., 12, 6, '001122334'),), np.linspace(-100, -40, 16)),
              Frame(.1, (Cell(True, True, VOICE, False, 35., 2, 3, 'ABCDE'),), np.linspace(-99, -39, 16))]
    write_trace(path, channels, frames, 351331250., 800000., bins=16)
    return path


def test_round_trip_and_owned_immutable_spectrum(trace_file):
    trace = Trace(trace_file)
    assert trace.channels == (Channel(28, 1, '3R', 351200000.),)
    assert trace.count == 2 and trace.bins == 16
    assert trace.frame(0).cells[0].encrypted
    assert trace.frame(1).cells[0].mode == VOICE
    np.testing.assert_allclose(trace.frame(1).spectrum, np.linspace(-99, -39, 16), atol=4e-6)
    assert not trace.frame(0).spectrum.flags.writeable
    with pytest.raises(IndexError):
        trace.frame(2)


@pytest.mark.parametrize('kind', ['magic', 'version', 'reserved', 'count', 'bins', 'frames',
                                 'truncated', 'trailing', 'time_nan', 'time_back', 'crc_nan',
                                 'crc_range', 'mode', 'flags', 'rx', 'spectrum_nan', 'duplicate_slot', 'utf8'])
def test_bad_files_rejected_by_both_readers(trace_file, kind):
    data = bytearray(trace_file.read_bytes())
    offset = HEADER.size + META.size
    stride = 8 + CELL.size + 16 * 4
    if kind == 'magic': data[0] = 0
    elif kind == 'version': struct.pack_into('<H', data, 8, 3)
    elif kind == 'reserved': struct.pack_into('<I', data, 20, 1)
    elif kind == 'count': struct.pack_into('<H', data, 10, 98)
    elif kind == 'bins': struct.pack_into('<I', data, 12, 65537)
    elif kind == 'frames': struct.pack_into('<I', data, 16, 1000000)
    elif kind == 'truncated': data.pop()
    elif kind == 'trailing': data.append(0)
    elif kind == 'time_nan': struct.pack_into('<d', data, offset, float('nan'))
    elif kind == 'time_back': struct.pack_into('<d', data, offset + stride, 0.)
    elif kind == 'crc_nan': struct.pack_into('<f', data, offset + 8 + 4, float('nan'))
    elif kind == 'crc_range': struct.pack_into('<f', data, offset + 8 + 4, 101.)
    elif kind == 'mode': data[offset + 10] = 255
    elif kind == 'flags': data[offset + 11] = 2
    elif kind == 'rx': data[offset + 8] = 2
    elif kind == 'spectrum_nan': struct.pack_into('<f', data, offset + 8 + CELL.size, float('nan'))
    elif kind == 'duplicate_slot': struct.pack_into('<H', data, HEADER.size, 0)
    elif kind == 'utf8': data[HEADER.size + 4] = 255
    trace_file.write_bytes(data)
    with pytest.raises(ValueError):
        Trace(trace_file)
    if NATIVE_VALIDATOR.is_file():
        result = subprocess.run([str(NATIVE_VALIDATOR), str(trace_file), '--validate'], capture_output=True, timeout=5)
        assert result.returncode != 0, kind


def test_write_failure_preserves_existing_file(trace_file):
    original = trace_file.read_bytes()
    channels = [Channel(1, 1, '3R', 351200000)]
    for frame in [Frame(0, (Cell(crc=101),), np.zeros(16)),
                  Frame(float('nan'), (Cell(),), np.zeros(16)),
                  Frame(0, (Cell(),), np.zeros(15))]:
        with pytest.raises(ValueError):
            write_trace(trace_file, channels, [frame], 351331250., 800000., bins=16)
        assert trace_file.read_bytes() == original
    assert not list(trace_file.parent.glob('*.part'))


@pytest.mark.parametrize('status,rx,playing,expected', [('Playing', 'OPEN', True, VOICE),
                                                    ('Key required', 'OPEN', False, KEY),
                                                    ('Data', 'CLOSE', False, 3)])
def test_channel_adapter_uses_separate_playback_and_reception(status, rx, playing, expected):
    view = ChannelView(1, rx_status=rx, audio_status=status, playback_active=playing, playback_updated_at=10.)
    cell = cell_from_channel(view, 10.1)
    assert cell.mode == expected and cell.playing == playing
    view.playback_updated_at = 0
    assert not cell_from_channel(view, 10.1).playing


def test_sync_burst_does_not_report_secret_flag_as_voice():
    view = ChannelView(1, rx_status='OPEN', protocol_status='Sync Burst', sacch={'CallStat': 1})
    cell = cell_from_channel(view, 10)
    assert cell.mode == CONTROL and not cell.encrypted


def test_unknown_rf_status_takes_precedence_over_recent_playback():
    from core.ui.replay import UNKNOWN
    view = ChannelView(1, rx_status='OPEN', audio_status='UNKNOWN',
                       playback_active=True, playback_updated_at=10.)
    cell = cell_from_channel(view, 10.1)
    assert cell.mode == UNKNOWN and not cell.playing


def test_unknown_classification_takes_precedence_over_sync_burst():
    from core.ui.replay import UNKNOWN
    view = ChannelView(1, rx_status='OPEN', protocol_status='Sync Burst', audio_status='UNKNOWN')
    assert cell_from_channel(view, 10.).mode == UNKNOWN


def test_voice_data_keeps_voice_mode_before_device_playback():
    view = ChannelView(1, rx_status='OPEN', audio_status='Playing', playback_active=False)
    cell = cell_from_channel(view, 10.)
    assert cell.mode == VOICE and not cell.playing


def test_display_modules_do_not_import_qt_or_gnuradio():
    for path in (ROOT / 'app/core/ui').glob('*.py'):
        source = path.read_text(encoding='utf-8')
        assert 'from PyQt' not in source and 'import PyQt' not in source and 'from gnuradio' not in source


def test_snapshot_samples_existing_aggregator_without_owning_radio():
    from core.pipeline.stack_supervisor import StatusAggregator
    from core.rf.spectrum import encode
    state = StatusAggregator()
    channels = [Channel(28, 1, '3R', 351200000.)]
    assert frame_from_aggregator(state, channels, 0., 10.) is None
    state.channels[28] = ChannelView(28, rx_status='OPEN', audio_status='Data', crc_percent=83.)
    state.spectrum = encode(np.linspace(-100, -40, 16).astype(np.float32), 1, 351331250, 800000)
    frame, center, rate = frame_from_aggregator(state, channels, .1, 10.)
    assert frame.cells[0].receiving and frame.cells[0].crc == 83
    assert frame.seconds == .1 and center == 351331250 and rate == 800000
    np.testing.assert_allclose(frame.spectrum, np.linspace(-100, -40, 16), atol=.04)


def test_generated_trace_uses_real_97_channel_plan():
    trace = Trace(ROOT / 'native_ui/data/demo.t98ui')
    assert len(trace.channels) == 97 and trace.count == 300
    assert trace.channels[27] == Channel(28, 1, '3R', 351200000.)
    assert abs(trace.frame(299).seconds - 29.9) < 1e-9
    assert all(len(trace.frame(i).spectrum) == 4096 for i in (0, 150, 299))
