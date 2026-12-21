# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI options 1〜2ビットの誤りを直す (ralcwi_fec) and 欠落は80msだけ補う (ralcwi_short_conceal), both default on."""
import json

import numpy as np
import pytest

from core.audio import independent_ralcwi as native
from core.audio import ralcwi_codec
from core.audio.recordings import AudioSettings


@pytest.fixture
def payload():
    m = ralcwi_codec.require().load_model()
    return m.pack([60]*4, [12]*4, [True]*4, [(1, 0, 0)]*4)


def flipped(payload, positions):
    bits = np.unpackbits(np.frombuffer(payload, np.uint8))
    bits[list(positions)] ^= 1
    return np.packbits(bits).tobytes()


def checked_positions():
    matrix = np.asarray(native._table().model.matrix) % 2
    return [int(j) for j in np.flatnonzero(matrix.any(0))]


def test_one_and_two_bit_errors_in_checked_bits_are_repaired(payload):
    table = native._table()
    assert table.model.unpack(payload)['valid']
    assert table.correct(payload) == (payload, 0)
    covered = checked_positions()
    for positions in ([covered[0]], [covered[37]], [covered[5], covered[150]], [covered[-1], covered[-2]]):
        damaged = flipped(payload, positions)
        assert not table.model.unpack(damaged)['valid']
        assert table.correct(damaged) == (payload, len(positions))


def test_decoder_plays_a_repaired_packet_only_with_the_option(payload):
    damaged = flipped(payload, checked_positions()[10:12])
    plain = native.IndependentRalcwi({'ralcwi_fec': False})
    plain.feed(damaged)
    assert not plain.last_valid and plain.metadata['corrected'] == 0
    fixed = native.IndependentRalcwi()
    fixed.feed(damaged)
    assert fixed.last_valid and fixed.packet_actions == ['RESEARCH_VOICE']*4
    assert fixed.metadata['corrected'] == 1 and fixed.metadata['corrected_bits'] == 2


def slot_rms(options, payload):
    """Slots: 0-1 voice, 2-5 lost, 6 voice. Returns the rms of each 80 ms slot's middle."""
    d = native.IndependentRalcwi(options)
    pcm = [d.feed(payload), d.feed(payload), d.feed(payload, missed=4)]
    pcm = np.concatenate(pcm + [d.finish()]).astype(float)
    return [float(np.sqrt(np.mean(pcm[k*640+160:k*640+480]**2))) for k in range(7)], d.metadata


def test_short_conceal_repeats_one_packet_then_plays_silence(payload):
    assert native._table().model.unpack(native._table().model.quiet_payload)['valid']
    long_rms, long_meta = slot_rms({'ralcwi_short_conceal': False}, payload)
    short_rms, short_meta = slot_rms(None, payload)
    voice = long_rms[1]
    assert min(long_rms[2:6]) > voice / 4                        # off: 6-packet repeat keeps sounding
    assert short_rms[2] > voice / 4                              # one packet repeated
    assert max(short_rms[3:6]) < voice / 100                     # then silence
    assert short_rms[6] > voice / 4                              # the next good packet plays
    assert short_meta['silenced'] == 3 and long_meta['silenced'] == 0
    assert (short_meta['valid'], short_meta['lost']) == (long_meta['valid'], long_meta['lost']) == (3, 4)


def test_failed_packets_count_toward_the_short_conceal_run(payload):
    bad = flipped(payload, checked_positions()[:5])                 # beyond 2-bit repair
    d = native.IndependentRalcwi({'ralcwi_short_conceal': True, 'ralcwi_fec': True})
    for p in (payload, bad, bad, bad, payload):
        d.feed(p)
    d.finish()
    meta = d.metadata
    assert meta['silenced'] == 2 and meta['valid'] == 2 and meta['packets'] == 5 and meta['corrected'] == 0


def test_options_default_on_and_need_real_booleans(tmp_path):
    path = tmp_path/'audio.json'
    settings = AudioSettings(path, tmp_path)
    values = settings.poll(0)
    assert values['ralcwi_fec'] is True and values['ralcwi_short_conceal'] is True
    path.write_text(json.dumps({'ralcwi_fec': False, 'ralcwi_short_conceal': 'no'}))
    values = settings.poll(1)
    assert values['ralcwi_fec'] is False and values['ralcwi_short_conceal'] is True
    assert not native.correct_errors({'ralcwi_fec': 1}) and native.short_conceal({}) and native.correct_errors(None)
