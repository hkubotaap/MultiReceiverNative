# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import dataclasses
from pathlib import Path
import struct
import subprocess

import numpy as np
import pytest

from core.pipeline.multi_stack_dashboard import ChannelView
from core.ui.replay import (Channel, Cell, DisplayDetails, Frame, Trace, write_trace,
                            cell_from_channel, DQPSK, PENDING, REPLAYING, MISMATCH, EXCLUDED, HEADER, META, CELL)

VALIDATOR = Path(__file__).resolve().parents[2] / 'native_ui/build/native_model_test.exe'


@pytest.fixture
def v2(tmp_path):
    path = tmp_path / 'details.t98ui'
    details = DisplayDetails('Sync Burst', '識別待ち', 'key=00123 | 探索中', 'UC 028  MK 006  平文?', 12.3)
    cell = Cell(True, False, DQPSK, False, 83., 28, 6, '001122334', details)
    write_trace(path, [Channel(28, 1, '3R', 351200000)],
                [Frame(0., (cell,), np.full(16, -100.))], 351331250, 800000, bins=16, version=2)
    return path, cell


def test_details_survive_python_and_cpp_readers(v2):
    path, cell = v2
    trace = Trace(path)
    assert trace.version == 2 and trace.frame(0).cells == (cell,)
    result = subprocess.check_output([str(VALIDATOR), str(path), '--dump-details'])
    present, age = struct.unpack_from('<Bd', result)
    assert present == 1 and age == cell.details.age
    at, values = 9, []
    for _ in range(4):
        length = struct.unpack_from('<I', result, at)[0]
        at += 4
        values.append(result[at:at+length].decode('utf-8'))
        at += length
    assert at == len(result)
    assert values == [cell.details.protocol, cell.details.audio, cell.details.secret, cell.details.sacch]


@pytest.mark.parametrize('kind', ['presence', 'age_nan', 'age_negative', 'utf8', 'unterminated', 'missing_flag', 'truncated'])
def test_bad_extended_fields_rejected_by_both_readers(v2, kind):
    path, _ = v2
    data = bytearray(path.read_bytes())
    ext = HEADER.size + META.size + 8 + CELL.size
    if kind == 'presence': data[ext] = 2
    elif kind == 'age_nan': struct.pack_into('<d', data, ext+1, float('nan'))
    elif kind == 'age_negative': struct.pack_into('<d', data, ext+1, -1.)
    elif kind == 'utf8': data[ext+9] = 255
    elif kind == 'unterminated': data[ext+9:ext+9+256] = b'x'*256
    elif kind == 'missing_flag': data[ext] = 0
    elif kind == 'truncated': data.pop()
    path.write_bytes(data)
    with pytest.raises(ValueError):
        Trace(path)
    result = subprocess.run([str(VALIDATOR), str(path), '--validate'], capture_output=True, timeout=5)
    assert result.returncode != 0


def test_version_one_cannot_silently_discard_extended_state(v2):
    path, cell = v2
    before = path.read_bytes()
    with pytest.raises(ValueError, match='version 2'):
        write_trace(path, [Channel(28, 1, '3R', 351200000)], [Frame(0., (cell,), np.zeros(16))],
                    351331250, 800000, bins=16)
    assert path.read_bytes() == before


@pytest.mark.parametrize('status,mode', [('DQPSK', DQPSK), ('Call state pending', PENDING),
                                      ('Replaying from start', REPLAYING), ('Key mismatch', MISMATCH), ('Excluded', EXCLUDED)])
def test_original_status_strings_are_not_collapsed(status, mode):
    view = ChannelView(28, rx_status='OPEN', audio_status=status, protocol_status='Voice',
                       last_update=100., secret_key=123, secret_status='Searching',
                       sacch=dict(UserCode=28, MakerCode=6, CallStat=0))
    cell = cell_from_channel(view, 10., wall_now=112.3, call_stat_verified=False)
    assert cell.mode == mode
    assert cell.details.audio == status and cell.details.protocol == 'Voice'
    assert cell.details.secret == 'key=00123 | Searching'
    assert cell.details.sacch.endswith('平文?')
    assert cell.details.age == pytest.approx(12.3)


def test_dqpsk_history_and_card_secret_fields_are_separate():
    view = ChannelView(28, rx_status='OPEN', protocol_status='Sync Burst', audio_status='DQPSK',
                       playback_active=True, playback_updated_at=10., sacch=dict(CallStat=1))
    cell = cell_from_channel(view, 10.1)
    assert cell.mode == DQPSK and not cell.playing and not cell.encrypted
    assert cell.details.sacch.endswith('秘話')


@pytest.mark.parametrize('details', [DisplayDetails('x'*256, '', '', '', 0.),
                                     DisplayDetails('', '', 'a\x00b', '', 0.),
                                     DisplayDetails('', '', '', '', float('nan'))])
def test_invalid_or_oversized_display_text_is_not_truncated(v2, details):
    path, cell = v2
    before = path.read_bytes()
    with pytest.raises(ValueError):
        write_trace(path, [Channel(28, 1, '3R', 351200000)],
                    [Frame(0., (dataclasses.replace(cell, details=details),), np.zeros(16))],
                    351331250, 800000, bins=16, version=2)
    assert path.read_bytes() == before


def test_version3_carries_repeater_group_labels_to_native_reader(tmp_path):
    """468/465 MHz repeater groups ("468中継", 9 bytes) do not fit the 8-byte v1/v2 label."""
    import subprocess
    from core.rf.channel_plan import BANDS_BY_KEY
    from core.ui.controller import encode_snapshot
    channels = tuple(Channel(c.slot_id, c.channel_number, c.group, c.frequency_hz) for c in BANDS_BY_KEY['468'].channels)
    frame = Frame(0., tuple(Cell() for _ in channels), np.full(16, -100.))
    with pytest.raises(ValueError):
        write_trace(tmp_path / 'v2.t98ui', channels, [frame], 468e6, 800000., bins=16, version=2)
    path = tmp_path / 'v3.t98ui'
    write_trace(path, channels, [frame], 468e6, 800000., bins=16, version=3)
    assert encode_snapshot(channels, frame, 468e6, 800000.) == path.read_bytes()
    trace = Trace(path)
    assert trace.version == 3 and trace.channels == channels and trace.channels[0].group == '468中継'
    from pathlib import Path
    native = Path(__file__).resolve().parents[2] / 'native_ui/build/native_model_test.exe'
    if not native.is_file():
        pytest.skip('Build native model test first')
    assert subprocess.run([str(native), str(path), 'check'], capture_output=True, text=True).stdout.strip() == '1 frames valid'
