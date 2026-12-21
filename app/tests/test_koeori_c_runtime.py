# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C worker runtime metadata must support comparison and PCM playback export."""
import numpy as np
from core.analysis import codec_comparison as cc,koeori_c
from core.analysis.ambe_voice import VoiceBurst
from vendor.ambe2 import bitio


def test_real_koeori_c_comparison_produces_playable_pcm():
    error,provenance=koeori_c.status()
    assert error is None,error
    assert provenance['device']=='CPU' and provenance['device_type']=='cpu'
    raw=bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(bytes(7))))
    burst=VoiceBurst((raw,)*4,1,3,True)
    try:
        result=cc.compare([burst,burst],['koeori-c'],repeats=2)
        row=result['codecs'][0]
        assert 'error' not in row,row.get('error')
        assert row['provenance']['runtime']['device']=='CPU'
        assert row['provenance']['backend']=='Koeori C'
        assert row['pcm'].shape==(1280,) and row['pcm'].dtype==np.int16
        assert cc.wav_bytes(row['pcm'])[:4]==b'RIFF'
        assert len(row['timings_seconds'])==2
    finally:koeori_c.close_shared()


if __name__=='__main__':
    test_real_koeori_c_comparison_produces_playable_pcm()
    print('Koeori C comparison, runtime CPU metadata and WAV generation: passed')
