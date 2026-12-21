# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Owned C PCM FIFO; the audio worker retains its existing condition/wakeup policy."""
from collections import deque
import ctypes as ct
import operator
import threading
from core.audio.listening_dsp import library


class NativePcmBlock:
    """Detached C node; PCM survives destruction of its source queue."""
    def __init__(self,dll):
        self._dll,self._lease=dll,None
        self.pointer=ct.c_void_p()
        self.length=ct.c_uint64()
        self.token=ct.c_uint64()

    def __len__(self):return self.length.value

    def to_bytes(self):
        if not self._lease:raise ValueError('Native PCM block is closed')
        return ct.string_at(self.pointer,self.length.value)

    def close(self):
        if self._lease:
            lease,self._lease=self._lease,None
            self._dll.listening_dsp_queue_release(lease)
            self.pointer=ct.c_void_p()

    def __del__(self):self.close()


class NativePcmQueue:
    def __init__(self,dll,handle,records=False):
        self._dll,self._handle,self._records=dll,handle,records
        self._metadata={}
        self._token=0
        self._version=0
        self._reference=None
        self._lock=threading.RLock()

    def __del__(self):
        handle=getattr(self,'_handle',None)
        if handle:
            self._handle=None
            self._dll.listening_dsp_queue_destroy(handle)

    @property
    def maxlen(self):return None

    def __len__(self):
        with self._lock:
            return len(self._reference) if self._reference is not None else self._dll.listening_dsp_queue_count(self._handle)

    def _item(self,index):
        pointer,length,token=ct.c_void_p(),ct.c_uint64(),ct.c_uint64()
        if self._dll.listening_dsp_queue_view(self._handle,index,ct.byref(pointer),ct.byref(length),ct.byref(token)):
            raise IndexError('deque index out of range')
        pcm=ct.string_at(pointer,length.value)
        return (pcm,self._metadata[token.value]) if self._records else pcm

    def __getitem__(self,index):
        index=operator.index(index)
        with self._lock:
            if self._reference is not None:return self._reference[index]
            if index<0:index+=len(self)
            if index<0 or index>=len(self):raise IndexError('deque index out of range')
            return self._item(index)

    def __iter__(self):
        with self._lock:
            if self._reference is not None:return iter(self._reference)
            version,size=self._version,len(self)
        def iterate():
            with self._lock:
                if self._version!=version:raise RuntimeError('deque mutated during iteration')
            for index in range(size):
                with self._lock:
                    if self._version!=version:raise RuntimeError('deque mutated during iteration')
                    item=self._item(index)
                yield item
            with self._lock:
                if self._version!=version:raise RuntimeError('deque mutated during iteration')
        return iterate()

    def _promote(self):
        items=list(self)
        self._reference=deque(items)
        handle,self._handle=self._handle,None
        self._dll.listening_dsp_queue_destroy(handle)
        self._metadata.clear()
        self._version+=1

    def append(self,item):
        with self._lock:
            if self._reference is not None:
                self._reference.append(item);return
            pcm=item
            if self._records:
                if type(item) is not tuple or len(item)!=2:
                    self._promote();self._reference.append(item);return
                pcm,metadata=item
            if type(pcm) is not bytes or self._token>=2**64-1:
                self._promote();self._reference.append(item);return
            token=self._token+1 if self._records else 0
            # Install metadata before C allocation; roll back on failure.
            if self._records:self._metadata[token]=metadata
            result=self._dll.listening_dsp_queue_append(self._handle,ct.c_char_p(pcm),len(pcm),token)
            if result:
                if self._records:self._metadata.pop(token,None)
                if result==-2:raise MemoryError('Native PCM queue allocation failed')
                raise ValueError('Invalid native PCM queue append')
            if self._records:self._token=token
            self._version+=1

    def extend(self,items):
        if items is self:items=list(self)
        for item in items:self.append(item)

    def popleft(self):
        with self._lock:
            if self._reference is not None:return self._reference.popleft()
            if not len(self):raise IndexError('pop from an empty deque')
            item=self._item(0)
            if self._records:
                pointer,length,token=ct.c_void_p(),ct.c_uint64(),ct.c_uint64()
                self._dll.listening_dsp_queue_view(self._handle,0,ct.byref(pointer),ct.byref(length),ct.byref(token))
                self._metadata.pop(token.value)
            if self._dll.listening_dsp_queue_drop(self._handle):raise RuntimeError('Native PCM queue drop failed')
            self._version+=1
            return item

    def take_native(self):
        with self._lock:
            if self._reference is not None or not hasattr(self._dll,'listening_dsp_queue_take'):
                return self.popleft()
            block=NativePcmBlock(self._dll)
            block._lease=self._dll.listening_dsp_queue_take(self._handle,ct.byref(block.pointer),ct.byref(block.length),ct.byref(block.token))
            if not block._lease:raise IndexError('pop from an empty deque')
            self._version+=1
            if self._records:
                try:metadata=self._metadata.pop(block.token.value)
                except BaseException:
                    block.close();raise
                return block,metadata
            return block

    def clear(self):
        with self._lock:
            if self._reference is not None:self._reference.clear();return
            self._dll.listening_dsp_queue_clear(self._handle)
            self._metadata.clear();self._version+=1

    def channel_sets(self):
        with self._lock:
            if not self._records:raise TypeError('PCM-only queue has no channel metadata')
            if self._reference is not None:return tuple(channels for _,channels in self._reference)
            return tuple(self._metadata.values())

    def byte_count(self):
        with self._lock:
            if self._reference is not None:
                return sum(len(item[0] if self._records else item) for item in self._reference)
            return self._dll.listening_dsp_queue_bytes(self._handle)

    def trim(self,queued,maximum):
        with self._lock:
            if (self._reference is not None or self._records or type(queued) is not int or type(maximum) is not int
                    or not -(2**63)<=queued<2**63 or not -(2**63)<=maximum<2**63):return None
            remaining,dropped,chunks=ct.c_int64(),ct.c_uint64(),ct.c_uint64()
            if self._dll.listening_dsp_queue_trim(self._handle,queued,maximum,ct.byref(remaining),ct.byref(dropped),ct.byref(chunks)):
                return None
            if chunks.value:self._version+=1
            return remaining.value,dropped.value,chunks.value


def pcm_queue(records=False):
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_queue_create'):return deque()
    handle=dll.listening_dsp_queue_create()
    return NativePcmQueue(dll,handle,records) if handle else deque()


def queued_channels(queue):
    return queue.channel_sets() if isinstance(queue,NativePcmQueue) else (channels for _,channels in queue)


def queued_pcm_bytes(queue):
    return queue.byte_count() if isinstance(queue,NativePcmQueue) else sum(len(pcm) for pcm,_ in queue)
