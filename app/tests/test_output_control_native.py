# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
from types import SimpleNamespace
import math
import numpy as np
from core.audio.output_control import OutputControl,WriteState,OPEN,FAILURE,SUCCESS


FIELDS=('stream_open_count','stream_reopen_count','write_calls','write_bytes','write_failures','underflow_count')

def worker():return SimpleNamespace(**dict.fromkeys(FIELDS,0))


def reference(w,streak,event,size,underflow,threshold,now,gain):
    if event==OPEN:
        if w.stream_open_count>0:w.stream_reopen_count+=1
        w.stream_open_count+=1;return streak,0,0.
    if event==FAILURE:
        w.write_failures+=1;return 0,12,0.
    w.write_calls+=1;w.write_bytes+=size
    action,until=1,0.
    if gain>0:action|=2;until=now+max(.3,size/96000)
    if underflow:
        w.underflow_count+=1;streak+=1
        if streak>=threshold:action|=4;streak=0
    else:streak=0
    return streak,action,until


def test_output_transition_sequence_and_deadline():
    control=OutputControl();assert control.dll is not None
    a,b=worker(),worker();streak=0;now=100.
    rng=np.random.default_rng(33)
    for i in range(6000):
        event=int(rng.choice([OPEN,FAILURE,SUCCESS,SUCCESS]))
        size=int(rng.choice([0,2,320,7680,28800,96000,192000]))
        underflow=bool(rng.integers(2));threshold=int(rng.choice([-1,0,1,3,5]))
        gain=float(rng.choice([0.,-1.,1.,float('nan'),float('inf')]))
        now+=.08
        actual=control.transition(a,event,size,underflow,threshold,now,gain)
        streak,action,until=reference(b,streak,event,size,underflow,threshold,now,gain)
        assert actual==(action,until),(i,actual,(action,until))
        assert control.streak==streak
        assert vars(a)==vars(b)


def test_counter_overflow_and_big_duration_fallback():
    for field in FIELDS:
        control=OutputControl();a,b=worker(),worker()
        setattr(a,field,2**64-1);setattr(b,field,2**64-1)
        streak=0
        for event in (OPEN,FAILURE,SUCCESS,SUCCESS):
            actual=control.transition(a,event,7680,True,3,100.,1.)
            streak,action,until=reference(b,streak,event,7680,True,3,100.,1.)
            assert actual==(action,until) and control.streak==streak and vars(a)==vars(b)
    for size in (2**53+1,2**64,2**100):
        control=OutputControl();a,b=worker(),worker()
        actual=control.transition(a,SUCCESS,size,False,3,100.,1.)
        streak,action,until=reference(b,0,SUCCESS,size,False,3,100.,1.)
        assert actual==(action,until) and vars(a)==vars(b)
    control.dll=None
    assert control.transition(a,FAILURE)==(12,0.)


def test_c_failure_is_atomic():
    control=OutputControl();dll=control.dll
    state=WriteState(0,0,2**64-1,0,0,0,0)
    before=bytes(state);action,until=ct.c_uint32(99),ct.c_double(98.)
    assert dll.library_audio_write_transition(ct.byref(state),SUCCESS,2,True,3,100.,1.,ct.byref(action),ct.byref(until))==-1
    assert bytes(state)==before and action.value==99 and until.value==98.
    assert dll.library_audio_write_transition(ct.byref(state),99,2,False,3,100.,1.,ct.byref(action),ct.byref(until))==-1
    assert bytes(state)==before


if __name__=='__main__':
    test_output_transition_sequence_and_deadline()
    test_counter_overflow_and_big_duration_fallback()
    test_c_failure_is_atomic()
    print('6000 output transitions, deadlines, overflow and fallback: exact; normal exit')
