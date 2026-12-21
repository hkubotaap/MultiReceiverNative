# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Reception state and pitch selection match the original algorithms exactly."""
import numpy as np
import pytest
import ctypes as ct

from core.audio import listening_dsp
from core.audio.plc import estimate_pitch,PitchConcealer
from core.audio.reception_quality import ReceptionQuality,COUNT_FIELDS


@pytest.fixture(autouse=True)
def native_available():
    if listening_dsp.library() is None:pytest.skip("Build native DSP first")


def test_pitch_uses_native_blas_and_preserves_near_ties():
    assert listening_dsp._numpy_dot() is not None
    rng=np.random.default_rng(44)
    histories=[np.zeros(580),np.ones(580)*3000,np.arange(580,dtype=float)]
    for period in (20,23,40,57,80,100,140):
        t=np.arange(580)
        histories.append(8000*np.sin(2*np.pi*t/period)+3200*np.sin(4*np.pi*t/period))
    histories += [rng.normal(0,3000,580) for _ in range(300)]
    for history in histories:
        actual=listening_dsp.estimate_pitch(history,160,20,140)
        assert actual is not None
        assert actual==estimate_pitch(history,native=False)


def test_borrowed_dot_matches_numpy_reduction():
    module,pointer,bits=listening_dsp._numpy_dot()
    integer=ct.c_int64 if bits==64 else ct.c_int32
    dot=ct.CFUNCTYPE(ct.c_double,integer,ct.c_void_p,integer,ct.c_void_p,integer)(pointer.value)
    rng=np.random.default_rng(91)
    for _ in range(100):
        history=rng.normal(0,3000,580);target=history[-160:];past=history[-217:-57]
        assert dot(160,target.ctypes.data,1,past.ctypes.data,1)==float(target@past)


def test_unknown_blas_provider_and_noncontiguous_history_use_reference(monkeypatch):
    history=np.random.default_rng(12).normal(0,1000,800)
    assert listening_dsp.estimate_pitch(history[::-1],160,20,140) is None
    assert estimate_pitch(history[::-1])==estimate_pitch(history[::-1],native=False)
    monkeypatch.setattr(listening_dsp,"_numpy_dot",lambda:None)
    assert estimate_pitch(history)==estimate_pitch(history,native=False)


def same_stats(actual,original):
    assert actual.counts==original.counts
    assert actual.max_gap_ms==original.max_gap_ms
    assert actual.percent==original.percent and actual.short_percent==original.short_percent
    if actual._native is not None:
        assert actual._native.values()==list(original.window)
        assert actual._native.values()[-25:]==list(original.short_window)
    else:
        assert list(actual.window)==list(original.window)
        assert list(actual.short_window)==list(original.short_window)


def test_reception_windows_counters_and_unknown_modes_match_reference(monkeypatch):
    from core.audio import reception_quality as module
    clock=[100.];monkeypatch.setattr(module.time,"monotonic",lambda:clock[0])
    actual,original=ReceptionQuality(),ReceptionQuality(native=False)
    assert actual._native is not None
    actual.session=original.session="comparison-session"
    rng=np.random.default_rng(92)
    for i in range(1500):
        q=dict(missed=[None,0,1,3,30,-1,True][i%7],mode=[0,1,2,3,4,5,None,True,"3"][i%9],
               parity_ok=bool(i%5),csm="" if i%3 else str(i))
        bad=[None if int(v)==2 else bool(v) for v in rng.integers(0,3,int(rng.integers(0,9)))]
        clock[0]+=.08
        actual.observe(q,bad);original.observe(q,bad)
        assert actual._native is not None
        same_stats(actual,original)
        assert actual.snapshot()==original.snapshot()
        assert actual.revision==original.revision
    assert all(type(actual.counts[name]) is int for name in COUNT_FIELDS)


@pytest.mark.parametrize("change",["counts","window","short_window","push","overflow","replace"])
def test_legacy_mutable_views_and_overflow_preserve_behavior(change):
    actual,original=ReceptionQuality(),ReceptionQuality(native=False)
    for _ in range(4):
        actual.observe({"missed":0},[False]*4);original.observe({"missed":0},[False]*4)
    for q in (actual,original):
        if change=="counts":q.counts["lost"]=2**70
        elif change=="window":q.window.append(None)
        elif change=="short_window":q.short_window.append(None)
        elif change=="push":q._push(None,1,0)
        elif change=="replace":q.counts=dict(q.counts)
    missed=2**63 if change=="overflow" else 1
    actual.observe({"missed":missed},[False,True,None,False])
    original.observe({"missed":missed},[False,True,None,False])
    assert actual._native is None
    same_stats(actual,original)


def test_periods_and_concealed_pcm_match_across_realistic_gaps():
    rng=np.random.default_rng(41)
    actual,original=PitchConcealer(),PitchConcealer(native=False)
    for i in range(50):
        voice=rng.integers(-6000,6000,640,dtype=np.int16)
        np.testing.assert_array_equal(actual.push(voice),original.push(voice))
        if i%4==0:
            np.testing.assert_array_equal(actual.conceal(641),original.conceal(641))
            assert actual.period==original.period


def test_native_counter_overflow_is_atomic():
    from core.audio.reception_native import NativeReception
    native=NativeReception(listening_dsp.library())
    assert native.observe({"missed":0},[False]*4)
    before=bytes(native.state),bytes(native.rates)
    assert not native.observe({"missed":2**63},[False]*4)
    assert bytes(native.state)==before[0]
    assert bytes(native.rates)==before[1]
