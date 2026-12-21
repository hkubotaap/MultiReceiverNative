# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from types import SimpleNamespace
from unittest.mock import patch
import ctypes as ct
import numpy as np
from core.audio import live_output


def reference(c,candidates,weights,now,end):
    for table in (c.playback_admitted,c.playback_refused):
        for ch,last in tuple(table.items()):
            if now-last>end:del table[ch]
    for ch in candidates:
        for table in (c.playback_admitted,c.playback_refused):
            if ch in table:table[ch]=now
    for ch in dict.fromkeys(candidates):
        if ch in c.priority_ids or ch in c.playback_admitted or ch in c.playback_refused:continue
        used=sum(ch not in c.priority_ids for ch in c.playback_admitted)
        if not c.max_playback or used<c.max_playback:c.playback_admitted[ch]=now
        else:c.playback_refused[ch]=now
    for ch in candidates:
        if ch in c.playback_refused and ch not in c.priority_ids:weights[ch]=0.


def test_limit_sequence_exact_with_dynamic_priority_and_limit():
    assert hasattr(live_output.library(),'listening_dsp_output_limit')
    rng=np.random.default_rng(12)
    a,b=[SimpleNamespace(playback_admitted={},playback_refused={},priority_ids=set(),max_playback=3) for _ in range(2)]
    identities=(a.playback_admitted,a.playback_refused)
    now=100.
    for i in range(2500):
        now+=float(rng.choice([0.,.08,.5,1.5,1.50001,3.]))
        candidates=[int(v) for v in rng.choice(30,size=int(rng.integers(31)))]
        priority=set(int(v) for v in rng.choice(30,size=int(rng.integers(6))))
        limit=int(rng.choice([-1,0,1,2,3,10]))
        a.priority_ids=b.priority_ids=priority
        a.max_playback=b.max_playback=limit
        weights_a,weights_b={999:.25},{999:.25}
        assert live_output.apply_limit(a,candidates,weights_a,now,1.5)
        reference(b,candidates,weights_b,now,1.5)
        assert list(a.playback_admitted.items())==list(b.playback_admitted.items()),i
        assert list(a.playback_refused.items())==list(b.playback_refused.items()),i
        assert weights_a==weights_b
        assert identities[0] is a.playback_admitted and identities[1] is a.playback_refused


def test_invalid_capacity_and_fallback():
    slots=(live_output.Slot*1)(live_output.Slot(7,100.,1,0))
    count=ct.c_uint32(1)
    ids=(ct.c_int64*1)(8)
    before=bytes(slots)
    assert live_output.library().listening_dsp_output_limit(slots,ct.byref(count),1,ids,1,ids,0,1,110.,1.5)==-1
    assert bytes(slots)==before and count.value==1
    c=SimpleNamespace(playback_admitted={},playback_refused={},priority_ids=set(),max_playback=3)
    assert not live_output.apply_limit(c,[2**80],{},100.,1.5)
    with patch.object(live_output,'library',return_value=None):
        assert not live_output.apply_limit(c,[1],{},100.,1.5)


if __name__=='__main__':
    test_limit_sequence_exact_with_dynamic_priority_and_limit()
    test_invalid_capacity_and_fallback()
    print('2500 output admission transitions, map identity/order: exact; normal exit')
