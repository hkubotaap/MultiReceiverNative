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
from core.audio import independent_ambe, library_decode


def test_real_frame_pcm_metadata_and_state():
    assert hasattr(library_decode.library(), 'library_decode_frame')
    rng = np.random.default_rng(1203)
    for backend in ('c', 'phase'):
        for shelf in (False, True):
            with patch.dict(os.environ, {'STD_T98_AMBE2_BACKEND':backend}):
                a,b = independent_ambe.IndependentAmbe(shelf), independent_ambe.IndependentAmbe(shelf)
            saved = None
            for i in range(180):
                raw = rng.integers(0,256,9,dtype=np.uint8).tobytes()
                info = rng.integers(0,256,7,dtype=np.uint8).tobytes()
                kind = i%3
                def run(engine):
                    if kind == 0: return engine.decode_raw(raw)
                    if kind == 1: return engine.decode_info(info,raw)
                    return engine.decode_clean(info)
                original = library_decode.decode_frame
                def checked(*args, **kwargs):
                    result = original(*args, **kwargs)
                    assert result is not None
                    return result
                with patch.object(library_decode,'decode_frame',side_effect=checked):
                    if kind == 1:
                        x,action = run(a)
                    else:
                        x,action = checked(a,raw=raw if kind==0 else None,info=info if kind==2 else None,kind=kind)
                with patch.object(library_decode,'decode_frame',return_value=None):
                    y,reference_action = run(b)
                np.testing.assert_array_equal(x,y)
                assert action == reference_action
                np.testing.assert_equal(a.last_meta,b.last_meta)
                assert (a.input_errors,a.soft_rejects) == (b.input_errors,b.soft_rejects)
                for name,value in vars(a.decoder.state).items():
                    np.testing.assert_equal(value,getattr(b.decoder.state,name))
                if saved is not None:
                    np.testing.assert_array_equal(saved[0],saved[1])
                saved=(x,x.copy())
                if i%29==28:
                    np.testing.assert_array_equal(a.missing(3),b.missing(3))


def test_soft_override_and_invalid_input_fallback():
    a = independent_ambe.IndependentAmbe()
    with patch.object(library_decode,'decode_frame',return_value=None):
        a.decode_raw(bytes(9),bytes(9))
        a.decode_info(bytes(7),bytes(9),bytes(9))
    assert library_decode.decode_frame(a,raw=bytes(8)) is None
    assert library_decode.decode_frame(a,info=bytes(6),kind=2) is None
    with patch.object(a,'_run',return_value=('override','VOICE')):
        assert a.decode_raw(bytes(9)) == ('override','VOICE')
    with patch.object(library_decode,'library',return_value=None):
        assert library_decode.decode_frame(a,raw=bytes(9)) is None


def test_binding_rebuilt_on_shelf_change():
    a,b = independent_ambe.IndependentAmbe(False),independent_ambe.IndependentAmbe(False)
    for shelf in (False, True, False):
        a.set_shelf(shelf); b.set_shelf(shelf)
        actual,action = a.decode_info(bytes(7),bytes(9))
        with patch.object(library_decode,'decode_frame',return_value=None):
            expected,reference = b.decode_info(bytes(7),bytes(9))
        np.testing.assert_array_equal(actual,expected)
        assert action == reference
        assert a._native_frame_binding[0] is a.decoder


if __name__ == '__main__':
    test_real_frame_pcm_metadata_and_state()
    test_soft_override_and_invalid_input_fallback()
    test_binding_rebuilt_on_shelf_change()
    print('720 real codec frames, both synthesis backends/shelves: exact; normal exit')
