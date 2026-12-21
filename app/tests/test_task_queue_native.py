# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import gc
import queue
import threading
import time
import weakref
from unittest.mock import patch
from core.audio import task_queue as module


def make(size):
    result=module.task_queue(size)
    assert isinstance(result,module.NativeTaskQueue)
    return result


def raises(error,operation):
    try:operation()
    except error:return
    raise AssertionError('expected '+str(error))


def test_fifo_capacity_timeouts_and_references():
    q=make(2)
    class Item:pass
    one,two=Item(),Item();reference=weakref.ref(one)
    q.put_nowait(one);q.put(two,timeout=0)
    assert q.qsize()==2 and q.full() and not q.empty()
    raises(queue.Full,lambda:q.put_nowait(None))
    start=time.monotonic();raises(queue.Full,lambda:q.put(None,timeout=.02))
    assert time.monotonic()-start>=.015
    del one;gc.collect();assert reference() is not None
    result=q.get_nowait();assert result is reference();q.task_done()
    del result;gc.collect();assert reference() is None
    assert q.get(timeout=0) is two;q.task_done();q.join()
    assert q.empty() and q.unfinished_tasks==0 and not q._refs
    raises(queue.Empty,lambda:q.get_nowait())
    raises(queue.Empty,lambda:q.get(timeout=.01))
    raises(ValueError,lambda:q.get(timeout=-1))
    raises(ValueError,q.task_done)
    q.put(None);assert q.get() is None;q.task_done()


def test_blocking_wake_and_nowait_not_blocked_by_waiter():
    q=make(1);q.put('first');started=threading.Event();done=threading.Event()
    def producer():
        started.set();q.put('second',timeout=2);done.set()
    thread=threading.Thread(target=producer);thread.start()
    try:
        assert started.wait(1);time.sleep(.02)
        start=time.monotonic();raises(queue.Full,lambda:q.put_nowait('third'))
        assert time.monotonic()-start<.2
        assert q.get()=='first';q.task_done()
        assert done.wait(1)
        assert q.get()=='second';q.task_done()
    finally:thread.join(3)
    assert not thread.is_alive();q.join()
    result=[];thread=threading.Thread(target=lambda:result.append(q.get(timeout=2)))
    thread.start();time.sleep(.02);q.put('wake');thread.join(3)
    assert result==['wake'];q.task_done()


def test_multi_producer_consumer_exact_once():
    q=make(17);result=[];errors=[]
    def producer(number):
        try:
            for i in range(1200):q.put((number,i),timeout=5)
        except Exception as exc:errors.append(exc)
    def consumer():
        try:
            while True:
                item=q.get(timeout=5)
                if item is None:q.task_done();break
                result.append(item);q.task_done()
        except Exception as exc:errors.append(exc)
    consumers=[threading.Thread(target=consumer) for _ in range(3)]
    producers=[threading.Thread(target=producer,args=(i,)) for i in range(3)]
    for thread in consumers+producers:thread.start()
    for thread in producers:thread.join(10)
    for _ in consumers:q.put(None,timeout=5)
    for thread in consumers:thread.join(10)
    assert not errors and all(not t.is_alive() for t in producers+consumers)
    assert len(result)==3600 and set(result)=={(p,i) for p in range(3) for i in range(1200)}
    assert q.unfinished_tasks==0 and not q._refs
    q.join()


def test_old_dll_fallback_and_failed_put_releases_reference():
    with patch.object(module,'library',lambda:None):assert isinstance(module.task_queue(3),queue.Queue)
    with patch.object(module,'library',lambda:object()):assert isinstance(module.task_queue(3),queue.Queue)
    q=make(1);q.put('full')
    class Item:pass
    item=Item();ref=weakref.ref(item)
    raises(queue.Full,lambda:q.put_nowait(item));del item;gc.collect()
    assert ref() is None and q.unfinished_tasks==1
    assert q.get()=='full';q.task_done()


def test_native_recording_worker_error_recovery_and_close():
    import tempfile
    from pathlib import Path
    import numpy as np
    from core.audio import recordings
    from test_recording_writer_native import packet
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);messages=[]
        worker=recordings.RecordingWorker(messages.append,native_queue=True)
        assert isinstance(worker.queue,module.NativeTaskQueue)
        original=worker._handle;failed=[]
        def handle(item):
            if not failed:
                failed.append(True)
                raise RuntimeError('injected single-packet failure')
            return original(item)
        worker._handle=handle
        try:
            with patch.object(recordings,'RECORDER_ERROR_LOG',root/'errors.log'):
                now=time.time();options={'data_dir':str(root)}
                for i in range(4):worker.submit(packet(),np.zeros(640,np.int16),options,now+i*.01)
                worker.note_key(2,123,1)
                worker.close()
        finally:
            if worker.thread.is_alive():worker.close()
        assert failed and worker.error is None and not worker.thread.is_alive()
        raws=list((root/'raw').rglob('*.t98raw'))
        assert len(raws)==1 and raws[0].stat().st_size==52+3*36
        assert messages and not worker.queue._refs
    with patch.object(recordings.RecordingWorker,'_run',lambda self:None):
        worker=recordings.RecordingWorker()
        worker.thread.join(1)
        assert isinstance(worker.queue,queue.Queue)
        worker.close()


if __name__=='__main__':
    test_fifo_capacity_timeouts_and_references()
    test_blocking_wake_and_nowait_not_blocked_by_waiter()
    test_multi_producer_consumer_exact_once()
    test_old_dll_fallback_and_failed_put_releases_reference()
    test_native_recording_worker_error_recovery_and_close()
    print('native FIFO, waits, references, 3600 concurrent tasks and fallback: passed')
