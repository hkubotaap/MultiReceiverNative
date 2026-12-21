# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import copy
import ctypes as ct
from collections import deque
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from core.audio import listening_dsp,receive_control


class Plc:
    def __init__(self):self.resets=0
    def reset(self):self.resets+=1


def controller():
    return SimpleNamespace(secret=None,data_run=0,in_data=False,key_mismatch=True,
        analysis_key=None,voice_quality=deque([(12.,.3)],maxlen=80),last_good=np.ones(160,np.int16),
        conceal_run=5,plc=Plc())


def test_prepare_sequence_matches_reference():
    assert hasattr(listening_dsp.library(),'listening_dsp_receive_prepare')
    rng=np.random.default_rng(1205)
    a,b=controller(),controller()
    for i in range(2400):
        quality=dict(crc_ok=bool(rng.integers(2)),parity_ok=bool(rng.integers(2)),
            mode=int(rng.integers(9)),sacch={'MsgType':int(rng.choice([0,1,2,3,10]))})
        packet=SimpleNamespace(quality=quality,call_stat=int(rng.integers(3)))
        key=int(rng.choice([0,123,456]))
        options=dict(listen_preserve_audio=bool(rng.integers(2)),rich_undefined_as_voice=bool(rng.integers(2)))
        result=receive_control.prepare_packet(a,packet,key,options)
        with patch.object(receive_control,'_native_prepare',return_value=None):
            expected=receive_control.prepare_packet(b,packet,key,options)
        assert result==expected
        for name in ('secret','data_run','in_data','key_mismatch','analysis_key','conceal_run'):
            assert getattr(a,name)==getattr(b,name),(i,name)
        assert list(a.voice_quality)==list(b.voice_quality)
        assert a.plc.resets==b.plc.resets
        assert (a.last_good is None)==(b.last_good is None)
        if i%11==0:
            a.key_mismatch=b.key_mismatch=True
            a.conceal_run=b.conceal_run=4
            a.voice_quality.append((100.,.2));b.voice_quality.append((100.,.2))
            a.last_good=b.last_good=np.ones(160,np.int16)


def test_fallback_and_atomic_overflow():
    a=controller()
    a.data_run=2**63-1
    state=(ct.c_int64*4)(-1,2**63-1,0,1)
    output=(ct.c_int32*4)(99,98,97,96)
    assert listening_dsp.library().listening_dsp_receive_prepare(state,0,16|8|32|64|2,output)==-1
    assert list(state)==[-1,2**63-1,0,1] and list(output)==[99,98,97,96]
    p=SimpleNamespace(quality={'mode':0},call_stat=0)
    receive_control.prepare_packet(a,p,0,{})
    assert a.data_run==2**63
    a=controller()
    for mode in (3.,'3',None):
        assert receive_control._native_prepare(a,{'mode':mode},0,0,False,False) is None
    # Explicit listening must not inspect malformed SACCH.
    receive_control.prepare_packet(a,SimpleNamespace(quality={'sacch':'ignored'},call_stat=1),123,
                                   {'listen_preserve_audio':True})
    assert a.secret is True
    with patch.object(listening_dsp,'library',return_value=None):
        assert receive_control._native_prepare(a,{},0,0,False,False) is None


if __name__=='__main__':
    test_prepare_sequence_matches_reference()
    test_fallback_and_atomic_overflow()
    print('2400 packet preparations and atomic fallback: exact; normal exit')
