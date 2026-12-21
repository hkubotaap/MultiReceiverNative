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
from core.audio import repair_wait as module
from core.audio import recordings


def test_20000_registry_events_match_original_dictionary():
    rng=random.Random(53);candidate=module.RepairWait();reference={}
    assert candidate.handle
    for step in range(20000):
        identity=(rng.randrange(32),rng.randrange(20));action=rng.randrange(4)
        if action<2:
            at=rng.choice([float('nan'),float('inf'),-float('inf')]) if step%997==0 else rng.randrange(2000)*.1
            record=object();reference.setdefault(identity,[]).append((at,record))
            candidate.add(identity,at,record)
        elif action==2:
            assert candidate.pop(identity,[])==reference.pop(identity,[])
        else:
            cutoff=rng.choice([float('nan'),-float('inf'),float('inf')]) if step%1009==0 else rng.randrange(2000)*.1
            limit=rng.choice([0,1,16,256])
            reference={key:pending for key,records in reference.items()
                       if (pending:=[(at,r) for at,r in records if at>=cutoff])}
            while len(reference)>limit:reference.pop(next(iter(reference)))
            candidate.expire(cutoff,limit)
        assert candidate.snapshot()==reference,step
        assert list(candidate.snapshot())==list(reference)
        assert len(candidate)==len(reference)


def test_expiry_equality_group_order_and_reference_release():
    candidate=module.RepairWait()
    class Record:pass
    old=Record();ref=weakref.ref(old)
    candidate.add(('a',1),10.,old);candidate.add(('a',1),130.,'keep')
    candidate.add(('b',2),140.,'other')
    del old;gc.collect();assert ref() is not None
    candidate.expire(10.);assert ref() is not None
    candidate.expire(10.0001);gc.collect();assert ref() is None
    assert candidate.pop(('a',1))==[(130.,'keep')]
    candidate.add(('a',1),1.,'new group')
    candidate.expire(-float('inf'),1)
    assert candidate.snapshot()=={('a',1):[(1.,'new group')]}
    # Removing a minimum invalidates the cached minimum even with NaN left.
    candidate.add(('c',3),float('nan'),'invalid')
    candidate.pop(('a',1));candidate.expire(-float('inf'))
    assert not candidate.snapshot()


def test_old_dll_and_unsupported_time_preserve_existing_records():
    for dll in (None,object()):
        with patch.object(module,'library',lambda:dll):
            candidate=module.RepairWait()
        candidate.add((1,2),10.,'one');candidate.expire(10.)
        assert candidate.pop((1,2))==[(10.,'one')]
    candidate=module.RepairWait();candidate.add((1,2),10.,'one')
    candidate.add((1,2),2**100,'big timestamp')
    assert candidate.handle is None
    candidate.expire(11.)
    assert candidate.pop((1,2))==[(2**100,'big timestamp')]


def test_worker_expires_before_key_dispatch_and_keeps_session_identity():
    worker=recordings.RecordingWorker.__new__(recordings.RecordingWorker)
    worker.pending_repairs=module.RepairWait();worker.sessions={}
    submitted=[];worker.repairs=SimpleNamespace(submit=submitted.append)
    stale=SimpleNamespace(decryption_key=0);exact=SimpleNamespace(decryption_key=0)
    other=SimpleNamespace(decryption_key=0)
    worker.pending_repairs.add((3,7),99.999,stale)
    worker.pending_repairs.add((3,7),100.,exact)
    worker.pending_repairs.add((3,8),101.,other)
    with patch.object(recordings.time,'monotonic',lambda:220.):worker._expire_pending_repairs()
    worker._note_key(recordings._RecordingKeyNotice(3,7,123))
    assert submitted==[exact] and exact.decryption_key==123
    assert stale.decryption_key==other.decryption_key==0
    assert worker.pending_repairs.snapshot()=={(3,8):[(101.,other)]}


def test_default_limit_is_sessions_not_recording_count():
    candidate=module.RepairWait()
    for group in range(300):
        for record in range(3):candidate.add((group,1),1000.,(group,record))
    candidate.expire(999.)
    assert list(candidate.snapshot())==[(g,1) for g in range(44,300)]
    assert sum(map(len,candidate.snapshot().values()))==256*3
    candidate.add((1,1),1000.,'new session')
    candidate.add((50,1),1000.,'same session')
    candidate.expire(999.)
    assert list(candidate.snapshot())==[(g,1) for g in range(45,300)]+[(1,1)]
    assert candidate.pop((50,1))[-1]==(1000.,'same session')


if __name__=='__main__':
    test_20000_registry_events_match_original_dictionary()
    test_expiry_equality_group_order_and_reference_release()
    test_old_dll_and_unsupported_time_preserve_existing_records()
    test_worker_expires_before_key_dispatch_and_keeps_session_identity()
    test_default_limit_is_sessions_not_recording_count()
    print('20000 repair registry events, deadline equality, references and key dispatch: exact')
