# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from collections import deque
import gc
import weakref
import numpy as np
from unittest.mock import patch
from core.audio import pcm_queue as module


def test_pcm_queue_random_sequence_and_trim():
    rng=np.random.default_rng(77)
    q,reference=module.pcm_queue(),deque()
    assert isinstance(q,module.NativePcmQueue)
    for i in range(7000):
        op=int(rng.integers(6))
        if op<3:
            pcm=rng.integers(0,256,int(rng.choice([0,1,8,160,7680])),dtype=np.uint8).tobytes()
            q.append(pcm);reference.append(pcm)
        elif op==3 and reference:assert q.popleft()==reference.popleft()
        elif op==4:
            queued=sum(map(len,reference))+int(rng.integers(-30,31))
            maximum=int(rng.integers(-30,20000))
            expected=queued;dropped=chunks=0
            while reference and expected>maximum:
                item=reference.popleft();expected-=len(item);dropped+=len(item);chunks+=1
            assert q.trim(queued,maximum)==(expected,dropped,chunks)
        else:q.clear();reference.clear()
        assert list(q)==list(reference)
        assert len(q)==len(reference) and q.byte_count()==sum(map(len,reference))
        if reference:assert q[0]==reference[0] and q[-1]==reference[-1]
    q.clear()
    assert q.byte_count()==0


def test_prepared_pcm_metadata_and_ownership():
    q=module.pcm_queue(records=True)
    assert isinstance(q,module.NativePcmQueue)
    channels={2,4}
    data=bytearray(b'abc')
    q.append((bytes(data),channels));data[0]=90
    assert q[0][0]==b'abc' and q[0][1] is channels
    assert module.queued_channels(q)==(channels,)
    assert module.queued_pcm_bytes(q)==3
    q.extend([(b'd',frozenset({5})),(b'',frozenset())])
    assert [x[0] for x in q]==[b'abc',b'd',b'']
    assert q.popleft()==(b'abc',channels)
    q.clear();assert not q and not q._metadata and q.byte_count()==0
    q.append((b'x',channels))
    assert q.popleft()==(b'x',channels)


def test_fallback_mutable_input_iterators_and_lifetime():
    q=module.pcm_queue()
    q.append(b'first')
    mutable=bytearray(b'second')
    q.append(mutable)
    assert q._reference is not None
    mutable[0]=88
    assert list(q)==[b'first',mutable]
    q=module.pcm_queue()
    q.extend([b'1',b'2']);q.extend(q)
    assert list(q)==[b'1',b'2',b'1',b'2']
    iterator=iter(q);assert next(iterator)==b'1'
    q.append(b'3')
    try:next(iterator)
    except RuntimeError:pass
    else:raise AssertionError('mutation during iteration was not detected')
    for index in (2**64, -(2**64)):
        try:q[index]
        except IndexError:pass
        else:raise AssertionError('out-of-range index wrapped')
    q.clear()
    try:q.popleft()
    except IndexError:pass
    else:raise AssertionError('empty queue must fail')
    q.append(b'x')
    assert q.trim(2**80,0) is None and list(q)==[b'x']
    reference=weakref.ref(q);del iterator,q;gc.collect();assert reference() is None
    with patch.object(module,'library',return_value=None):assert isinstance(module.pcm_queue(),deque)


if __name__=='__main__':
    test_pcm_queue_random_sequence_and_trim()
    test_prepared_pcm_metadata_and_ownership()
    test_fallback_mutable_input_iterators_and_lifetime()
    print('7000 FIFO operations, trim/clear/metadata/GC/fallback: exact; normal exit')
