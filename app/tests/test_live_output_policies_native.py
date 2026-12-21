# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from collections import deque
from types import SimpleNamespace
import copy
from unittest.mock import patch
import numpy as np
from core.audio import live_output


def reference_select(c,candidates):
    if c.playback_mode!='sequential':c._sequential_active=None;return candidates
    candidates=[call for call in candidates if call.channel_id not in c.mute_ids
                and (not c.solo_ids or call.channel_id in c.solo_ids)]
    active=c._sequential_active
    if active is not None and (active.channel_id in c.mute_ids or c.solo_ids and active.channel_id not in c.solo_ids):
        active=c._sequential_active=None
    if active is not None and not active.closed and not (active.finished and not active.queued and not active.has_output):
        return [active] if active in candidates else []
    c._sequential_active=min(candidates,key=lambda call:call._audio_order,default=None)
    return [c._sequential_active] if c._sequential_active is not None else []


def test_sequential_and_simultaneous_selection():
    rng=np.random.default_rng(12)
    for i in range(2400):
        calls=[SimpleNamespace(channel_id=j,_audio_order=int(rng.integers(20)),closed=bool(rng.integers(2)),
            finished=bool(rng.integers(2)),queued=int(rng.integers(3)),has_output=bool(rng.integers(2))) for j in range(12)]
        candidates=[calls[j] for j in rng.choice(12,size=int(rng.integers(13)),replace=False)]
        active=calls[int(rng.integers(12))] if i%4 else None
        kwargs=dict(playback_mode='sequential' if i%3 else 'simultaneous',
            mute_ids=set(int(x) for x in rng.choice(12,size=3)),solo_ids=set(int(x) for x in rng.choice(12,size=3)) if i%2 else set(),
            _sequential_active=active)
        a,b=SimpleNamespace(**kwargs),SimpleNamespace(**kwargs)
        expected=reference_select(b,candidates)
        actual=live_output.select_replays(a,candidates)
        assert actual is not None
        assert len(actual)==len(expected) and all(x is y for x,y in zip(actual,expected))
        assert a._sequential_active is b._sequential_active


def test_duck_priority_hold_and_exclusions():
    rng=np.random.default_rng(13)
    until=0.
    now=100.
    for i in range(2000):
        now+=float(rng.choice([0.,.08,.5,1.5,2.]))
        channels=[int(x) for x in rng.choice(30,size=int(rng.integers(31)))]
        audible=set(int(x) for x in rng.choice(30,size=int(rng.integers(31))))
        priority=set(int(x) for x in rng.choice(30,size=int(rng.integers(8))))
        weights={int(x):0. for x in rng.choice(30,size=5)}
        expected=dict(weights)
        if any(ch in priority and ch not in weights for ch in audible):until=now+1.5
        if priority and now<until:
            for ch in channels:
                if ch not in priority and ch not in expected:expected[ch]=.25
        c=SimpleNamespace(priority_ids=priority,priority_active_until=0. if i==0 else previous,duck_gain=.25)
        assert live_output.apply_duck(c,channels,audible,weights,now,1.5)
        assert c.priority_active_until==until and weights==expected
        previous=until


def test_prefill_readiness_and_fallback():
    rng=np.random.default_rng(14)
    for i in range(1600):
        states={ch:SimpleNamespace(pending_bytes=int(rng.choice([0,1280,7680])),primed=bool(rng.integers(2)),
            pending_pcm=deque([b'x']*int(rng.integers(12))),last_enqueue_at=float(rng.choice([98.,99.5,100.]))) for ch in range(10)}
        c=SimpleNamespace(pending_channels=states,prefill_frames=int(rng.integers(1,10)),
            _writing_channels=set(int(x) for x in rng.choice(10,size=2)),prepared=[(b'x',{3,5})])
        expected=set()
        reference=copy.deepcopy(states)
        for ch,state in reference.items():
            if state.pending_bytes<=0:continue
            if not state.primed and (len(state.pending_pcm)>=c.prefill_frames or ch in c._writing_channels
                or ch in {3,5} or 100.-state.last_enqueue_at>=.5):state.primed=True
            if state.primed:expected.add(ch)
        assert live_output.ready_channels(c,100.,.5)==expected
        assert [s.primed for s in states.values()]==[s.primed for s in reference.values()]
    with patch.object(live_output,'library',return_value=None):
        assert live_output.ready_channels(c,100.,.5) is None
        assert live_output.select_replays(SimpleNamespace(),[]) is None
        assert not live_output.apply_duck(SimpleNamespace(),[],set(),{},100.,1.5)


def test_held_call_does_not_inspect_unused_order():
    active=SimpleNamespace(channel_id=1,closed=False,finished=False,queued=0,has_output=False)
    c=SimpleNamespace(playback_mode='sequential',mute_ids=set(),solo_ids=set(),_sequential_active=active)
    assert live_output.select_replays(c,[])==[] and c._sequential_active is active
    assert live_output.select_replays(c,[active])==[active]
    c._sequential_active=None
    active._audio_order=2**80
    assert live_output.select_replays(c,[active]) is None
    c.playback_mode='simultaneous'
    assert live_output.select_replays(c,[active])==[active] and c._sequential_active is None


if __name__=='__main__':
    test_sequential_and_simultaneous_selection()
    test_duck_priority_hold_and_exclusions()
    test_prefill_readiness_and_fallback()
    test_held_call_does_not_inspect_unused_order()
    print('2400 selections, 2000 priority transitions, 1600 prefill snapshots: exact; normal exit')
