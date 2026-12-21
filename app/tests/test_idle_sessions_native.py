# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import gc
import math
import random
import weakref
from types import SimpleNamespace
from unittest.mock import patch
from core.audio import idle_sessions as module
from core.audio import recordings


class Record(module.IdleClock):
    def __init__(self,at):self.last_at=at


def test_15000_clock_updates_and_expiry_plans_exact():
    rng=random.Random(519);sessions=module.IdleSessions();assert sessions.handle
    reference={}
    for i in range(15000):
        key=rng.randrange(97);action=rng.randrange(4)
        at=rng.choice([float('nan'),float('inf'),-float('inf')]) if i%479==0 else rng.randrange(-100,1000)*.1
        if action==0 and key not in sessions:
            record=Record(at);sessions[key]=record;reference[key]=record
        elif action==1 and key in sessions:sessions[key].last_at=at
        elif action==2:sessions.pop(key,None);reference.pop(key,None)
        now=rng.choice([float('nan'),float('inf'),-float('inf')]) if i%491==0 else rng.randrange(-100,1000)*.1
        expected=[(key,record) for key,record in reference.items() if now-record.last_at>2]
        assert list(sessions.expired(now))==expected,i
        assert list(sessions)==list(reference)
        if i%17==0:
            for key,record in expected:del sessions[key];del reference[key]
    assert sessions.handle


def test_exact_boundary_backward_clock_and_no_scan_fast_path():
    sessions=module.IdleSessions();record=Record(100.);sessions[1]=record
    with patch.object(sessions,'_expired',side_effect=AssertionError('premature C scan')):
        assert list(sessions.expired(102.))==[]
        record.last_at=101.
        assert list(sessions.expired(102.))==[]
    assert list(sessions.expired(math.nextafter(103.,float('inf'))))==[(1,record)]
    # A refreshed cell can stay active even after the old lower bound expired.
    record.last_at=200.
    assert list(sessions.expired(104.))==[]
    assert sessions.bound.value==200.
    record.last_at=90.
    assert sessions.bound.value==90.
    assert list(sessions.expired(104.))==[(1,record)]
    del sessions[1];assert record._idle_stamp.owner is None


def test_old_dll_unsupported_values_and_replacement_order():
    for dll in (None,object()):
        with patch.object(module,'library',lambda:dll):sessions=module.IdleSessions()
        sessions[1]=Record(1.)
        assert list(sessions.expired(4.))==[(1,sessions[1])]
    sessions=module.IdleSessions();a=Record(0.);b=Record(10.)
    sessions.update({1:a,2:b})
    a.last_at=2**100
    assert list(sessions.expired(2**100+3))==[(1,a),(2,b)]
    a.last_at=0.;assert sessions._unsupported==0
    sessions[1]=Record(20.)
    assert list(sessions)==[1,2] and sessions.handle is None
    assert sessions.popitem()[0]==2
    sessions|={3:Record(0.)};assert list(sessions)==[1,3]
    assert sessions.setdefault(1) is sessions[1]
    sessions.clear();assert not sessions
    sessions=module.IdleSessions();sessions[1]=SimpleNamespace(last_at=0.)
    assert sessions.handle is None
    assert len(list(sessions.expired(3.)))==1


def test_borrowed_cells_live_until_unregistered_and_registry_gc():
    sessions=module.IdleSessions();record=Record(0.);ref=weakref.ref(record)
    sessions[1]=record;del record;gc.collect();assert ref() is not None
    assert len(list(sessions.expired(3.)))==1
    sessions.clear();gc.collect();assert ref() is None
    sessions[2]=Record(0.);registry_ref=weakref.ref(sessions)
    del sessions;gc.collect();assert registry_ref() is None


def test_worker_close_order_and_partial_failure():
    worker=recordings.RecordingWorker.__new__(recordings.RecordingWorker)
    worker.sessions=module.IdleSessions();closed=[]
    for key in range(3):worker.sessions[key]=Record(0.)
    def close(key,record):
        closed.append(key)
        if key==1:raise OSError('close failed')
    worker._safe_close=close
    try:worker._expire_sessions(3.)
    except OSError:pass
    else:raise AssertionError('close error ignored')
    assert closed==[0,1] and list(worker.sessions)==[2]
    # Preserve lazy reference arithmetic failure after earlier closes.
    worker.sessions=module.IdleSessions();worker.sessions[0]=Record(0.)
    worker.sessions[1]=Record(None);closed=[]
    worker._safe_close=lambda key,record:closed.append(key)
    try:worker._expire_sessions(3.)
    except TypeError:pass
    else:raise AssertionError('unsupported timestamp arithmetic ignored')
    assert closed==[0] and list(worker.sessions)==[1]


if __name__=='__main__':
    test_15000_clock_updates_and_expiry_plans_exact()
    test_exact_boundary_backward_clock_and_no_scan_fast_path()
    test_old_dll_unsupported_values_and_replacement_order()
    test_borrowed_cells_live_until_unregistered_and_registry_gc()
    test_worker_close_order_and_partial_failure()
    print('15000 idle plans, clock boundaries, borrowed lifetimes and close order: exact')
