# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Bounded native FIFO; Python owns opaque task references and completion counts."""
import ctypes as ct
import math
import queue
import threading
import time
from core.audio.listening_dsp import library


class NativeTaskQueue:
    def __init__(self,maxsize,dll):
        self.handle=None
        self.maxsize,self.dll=maxsize,dll
        # Immediate operations cannot wait for a Python thread. Keeping the GIL
        # avoids a release/reacquire on every burst; blocking waits use CDLL.
        self._quick=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.POINTER(ct.c_uint64),ct.c_int,ct.c_uint32)(
            ct.cast(dll.listening_dsp_task_transfer,ct.c_void_p).value)
        self._refs={}
        self._next=0
        self._done=threading.Condition()
        self.unfinished_tasks=0
        handle=dll.listening_dsp_task_create(maxsize)
        if not handle:raise MemoryError('Native task queue allocation failed')
        self.handle=handle

    def _transfer(self,token,put,block,timeout):
        failure=queue.Full if put else queue.Empty
        if not block:
            milliseconds=0
        elif timeout is None:
            milliseconds=0xffffffff
        else:
            if timeout<0:raise ValueError("'timeout' must be a non-negative number")
            if not math.isfinite(timeout):raise OverflowError('Timeout is not finite')
            # Finite waits longer than DWORD range are split at the C boundary.
            deadline=time.monotonic()+timeout
            milliseconds=min(0xfffffffe,math.ceil(timeout*1000))
        error=self._quick(self.handle,ct.byref(token),put,0)
        if not error:return
        if error!=258:raise ct.WinError(error)
        if not block:raise failure
        while True:
            error=self.dll.listening_dsp_task_transfer(self.handle,ct.byref(token),put,milliseconds)
            if not error:return
            if error!=258:raise ct.WinError(error)
            if not block or timeout is None:raise failure
            left=deadline-time.monotonic()
            if left<=0:raise failure
            milliseconds=min(0xfffffffe,math.ceil(left*1000))

    def put(self,item,block=True,timeout=None):
        # Publish strong references and reserve completion accounting before C
        # can expose the token. Never hold this lock across a native wait:
        # recording submit_nowait must stay responsive during a blocked close.
        with self._done:
            token=ct.c_uint64(self._next)
            self._next=(self._next+1)&0xffffffffffffffff
            if token.value in self._refs:raise OverflowError('Task token exhausted')
            self._refs[token.value]=item
            self.unfinished_tasks+=1
        try:self._transfer(token,True,block,timeout)
        except BaseException:
            with self._done:
                del self._refs[token.value]
                self.unfinished_tasks-=1
                if not self.unfinished_tasks:self._done.notify_all()
            raise

    def put_nowait(self,item):return self.put(item,False)

    def get(self,block=True,timeout=None):
        token=ct.c_uint64()
        self._transfer(token,False,block,timeout)
        with self._done:return self._refs.pop(token.value)

    def get_nowait(self):return self.get(False)
    def qsize(self):return self.dll.listening_dsp_task_count(self.handle)
    def empty(self):return self.qsize()==0
    def full(self):return self.qsize()>=self.maxsize

    def task_done(self):
        with self._done:
            if self.unfinished_tasks<=0:raise ValueError('task_done() called too many times')
            self.unfinished_tasks-=1
            if not self.unfinished_tasks:self._done.notify_all()

    def join(self):
        with self._done:
            while self.unfinished_tasks:self._done.wait()

    def __del__(self):
        # Every active method holds self, keeping this queue alive during waits.
        # No native worker retains the handle or dereferences Python objects.
        handle=getattr(self,'handle',None)
        if handle:
            self.handle=None
            self.dll.listening_dsp_task_destroy(handle)


def task_queue(maxsize):
    dll=library()
    if (type(maxsize) is int and 0<maxsize<=0xffffffff and dll is not None
            and hasattr(dll,'listening_dsp_task_create')):
        return NativeTaskQueue(maxsize,dll)
    return queue.Queue(maxsize)
