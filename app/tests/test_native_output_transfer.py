# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
import gc
import threading
import time
import weakref
from unittest.mock import patch
import numpy as np
from core.audio.pcm_queue import pcm_queue,NativePcmQueue,NativePcmBlock
from core.audio import live_writer
from test_live_writer_native import fake_sd
import std_t98_multi_audio_service as service


def wait_until(predicate):
    deadline=time.monotonic()+2.
    while not predicate() and time.monotonic()<deadline:time.sleep(.005)
    assert predicate()


def test_detached_node_survives_queue_and_writes_without_copy():
    q=pcm_queue(records=True)
    assert isinstance(q,NativePcmQueue)
    pcm=np.arange(-80,80,dtype=np.int16).tobytes()
    channels=frozenset({3})
    q.append((pcm,channels));block,metadata=q.take_native()
    assert isinstance(block,NativePcmBlock) and metadata is channels
    reference=weakref.ref(q);q.clear();del q;gc.collect();assert reference() is None
    assert block.to_bytes()==pcm
    sd,fake=fake_sd();writer=live_writer.open_native(sd,None,None)
    with patch.object(block,'to_bytes',side_effect=AssertionError('PCM was copied to Python')):
        assert writer.write(block) is False
    expected=2166136261
    for byte in pcm:expected=((expected^byte)*16777619)&0xffffffff
    assert fake.test_value(8)==expected
    writer.close();block.close();block.close();assert not block._lease
    try:block.to_bytes()
    except ValueError:pass
    else:raise AssertionError('released PCM was used')


def test_retry_wait_cancelled_by_close_without_losing_lifetime():
    sd,fake=fake_sd();fake.test_configure(-9999,0,0)
    output=service.AudioOutputWorker(2,None,True,1.)
    output.prepared.append((bytes(320),frozenset({7})));output.render_finished=True
    blocks=[];original=output.prepared.take_native
    def take():
        result=original();blocks.append(result[0]);return result
    with patch.object(service,'sd',sd),patch.object(service,'AUDIO_RECOVERY_DELAY_SEC',10.),patch.object(output.prepared,'take_native',side_effect=take):
        output.thread.start()
        wait_until(lambda:fake.test_value(0)>=1)
        started=time.monotonic();output.close();elapsed=time.monotonic()-started
    assert elapsed<1. and not output.thread.is_alive()
    assert output.output_error is None and output.write_calls==0 and not output.played_until
    assert len(blocks)==1 and not blocks[0]._lease


def test_speaker_change_interrupts_retry_and_keeps_same_pcm():
    sd,fake=fake_sd();fake.test_configure(-9999,0,0)
    output=service.AudioOutputWorker(2,None,True,1.)
    pcm=np.full(160,1200,np.int16).tobytes()
    output.prepared.append((pcm,frozenset({7})));output.render_finished=True
    with patch.object(service,'sd',sd),patch.object(service,'AUDIO_RECOVERY_DELAY_SEC',10.),patch.object(service,'resolve_output',return_value=5),patch.object(NativePcmBlock,'to_bytes',side_effect=AssertionError('copied')):
        output.thread.start()
        try:
            wait_until(lambda:fake.test_value(0)>=1)
            fake.test_configure(0,0,0)
            output.set_speaker('test-speaker')
            output.thread.join(timeout=1.)
            assert not output.thread.is_alive()
            assert fake.test_value(6)==5 and fake.test_value(2)==1
            assert output.write_bytes==len(pcm) and output.output_error is None
            assert set(output.played_until)=={7}
        finally:output.close()


def test_clear_during_blocking_write_does_not_free_inflight_pcm():
    sd,fake=fake_sd()
    fake.test_block_write.argtypes=[ct.c_int];fake.test_block_write.restype=None
    fake.test_wait_writing.argtypes=[ct.c_ulong];fake.test_wait_writing.restype=ct.c_int
    fake.test_release_write.argtypes=[];fake.test_release_write.restype=None
    fake.test_block_write(1)
    output=service.AudioOutputWorker(2,None,True,1.)
    pcm=np.arange(160,dtype=np.int16).tobytes()
    output.prepared.extend([(pcm,frozenset({3})),(b'\x00\x00',frozenset({4}))])
    output.render_finished=True
    closer=None
    with patch.object(service,'sd',sd):
        output.thread.start()
        try:
            assert fake.test_wait_writing(1000)
            closer=threading.Thread(target=output.close);closer.start()
            wait_until(lambda:output.closed and not output.prepared)
            fake.test_release_write()
            closer.join(timeout=2.);output.thread.join(timeout=1.)
            assert not closer.is_alive() and not output.thread.is_alive()
            expected=2166136261
            for byte in pcm:expected=((expected^byte)*16777619)&0xffffffff
            assert fake.test_value(8)==expected and fake.test_value(2)==1
            assert output.write_bytes==len(pcm) and output.output_error is None
        finally:
            fake.test_release_write();output.close()
            if closer is not None:closer.join(timeout=2.)
            fake.test_block_write(0)


if __name__=='__main__':
    test_detached_node_survives_queue_and_writes_without_copy()
    test_retry_wait_cancelled_by_close_without_losing_lifetime()
    test_speaker_change_interrupts_retry_and_keeps_same_pcm()
    test_clear_during_blocking_write_does_not_free_inflight_pcm()
    print('direct C PCM transfer, retry cancellation, speaker switch, inflight lifetime: passed; no hardware opened')
