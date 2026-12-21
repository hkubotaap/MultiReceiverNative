# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
from unittest.mock import patch
import numpy as np
from core.audio import independent_ambe,library_decode


def test_soft_accept_reject_pcm_meta_and_state():
    assert hasattr(library_decode.library(),'library_decode_soft_frame')
    rng=np.random.default_rng(1204)
    for backend in ('c','phase'):
        for shelf in (False,True):
            with patch.dict(os.environ,{'STD_T98_AMBE2_BACKEND':backend}):
                a,b=independent_ambe.IndependentAmbe(shelf),independent_ambe.IndependentAmbe(shelf)
            bitio=a._mod.bitio
            for i in range(120):
                u=[int(rng.integers(1<<width)) for width in (12,12,11,14)]
                c=bitio.encode_u(u)
                hard=c.copy()
                for bit in rng.choice(24,size=i%9,replace=False):hard[0]^=1<<int(bit)
                for bit in rng.choice(23,size=i%7,replace=False):hard[1]^=1<<int(bit)
                raw=bitio.c_to_dibit36(hard)
                if i%3==0:
                    invalid=c.copy();invalid[2]^=1
                    soft=bitio.c_to_dibit36(invalid)
                elif i%3==1:
                    soft=rng.integers(0,256,9,dtype=np.uint8).tobytes()
                else:
                    soft=bitio.c_to_dibit36(c)
                original=library_decode.decode_frame
                def checked(*args,**kwargs):
                    result=original(*args,**kwargs)
                    assert result is not None
                    return result
                with patch.object(library_decode,'decode_frame',side_effect=checked):
                    if i%2:
                        x,action=a.decode_info(bytes(7),raw,soft)
                    else:
                        x,action=checked(a,raw=raw,soft=soft)
                with patch.object(library_decode,'decode_frame',return_value=None):
                    y,reference=b.decode_info(bytes(7),raw,soft) if i%2 else b.decode_raw(raw,soft)
                np.testing.assert_array_equal(x,y)
                assert action==reference
                np.testing.assert_equal(a.last_meta,b.last_meta)
                assert (a.input_errors,a.soft_rejects)==(b.input_errors,b.soft_rejects)
                for name,value in vars(a.decoder.state).items():
                    np.testing.assert_equal(value,getattr(b.decoder.state,name))
            assert a.soft_rejects>=40


def test_soft_invalid_length_and_custom_strict_fallback():
    a=independent_ambe.IndependentAmbe()
    assert library_decode.decode_frame(a,raw=bytes(9),soft=bytes(8)) is None
    with patch.object(a,'_run_strict',return_value=('custom','VOICE')):
        assert a.decode_raw(bytes(9),bytes(9))==('custom','VOICE')
    with patch.object(library_decode,'library',return_value=None):
        assert library_decode.decode_frame(a,raw=bytes(9),soft=bytes(9)) is None


if __name__=='__main__':
    test_soft_accept_reject_pcm_meta_and_state()
    test_soft_invalid_length_and_custom_strict_fallback()
    print('480 soft frames, accepted/rejected, both codec backends/shelves: exact; normal exit')
