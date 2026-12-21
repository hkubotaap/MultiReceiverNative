# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Ordered active sessions with borrowed timestamp cells and native idle planning."""
import ctypes as ct
import struct
from core.audio.listening_dsp import library


class IdleStamp(ct.Structure):
    _fields_=[('at',ct.c_double),('valid',ct.c_uint32),('reserved',ct.c_uint32)]


class IdleClock:
    @property
    def last_at(self):return self._last_at
    @last_at.setter
    def last_at(self,value):
        self._last_at=value
        stamp=self.__dict__.get('_idle_stamp')
        if stamp is None:
            stamp=self._idle_stamp=IdleStamp();stamp.owner=None
        valid=type(value) is float or type(value) is int and abs(value)<=2**53
        owner=stamp.owner
        was_valid=stamp.valid
        if owner is not None:
            if valid!=was_valid:owner._unsupported+=-1 if valid else 1
            # A backward timestamp update must lower the conservative bound.
            if valid and value<owner.bound.value:owner.bound.value=value
        if valid:stamp.at=value
        if valid!=was_valid:stamp.valid=valid


def reference_expired(sessions,now):
    # Yield lazily: an unsupported later timestamp must not prevent earlier
    # expired sessions from closing before the original arithmetic raises.
    for channel,recording in tuple(sessions.items()):
        if now-recording.last_at>2:yield channel,recording


class IdleSessions(dict):
    def __init__(self,native=True):
        super().__init__()
        self.handle=None;self.dll=None;self.bound=ct.c_double(float('inf'))
        self._entries={};self._by_token={};self._next=0;self._unsupported=0
        dll=library() if native else None
        if dll is not None and hasattr(dll,'listening_dsp_idle_create'):
            self.dll=dll
            self.handle=dll.listening_dsp_idle_create(ct.byref(self.bound))
            if not self.handle:raise MemoryError('Idle session allocation failed')
            self._add=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.c_uint64,ct.c_void_p)(
                ct.cast(dll.listening_dsp_idle_add,ct.c_void_p).value)
            self._drop=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.c_uint64)(
                ct.cast(dll.listening_dsp_idle_drop,ct.c_void_p).value)
            self._expired=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.c_double,
                ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64))(
                ct.cast(dll.listening_dsp_idle_expired,ct.c_void_p).value)

    def _retire(self):
        if self.handle:
            handle,self.handle=self.handle,None
            self.dll.listening_dsp_idle_destroy(handle)
        for token,recording,stamp in self._entries.values():stamp.owner=None
        self._entries.clear();self._by_token.clear();self._unsupported=0

    def __setitem__(self,key,recording):
        if self.handle:
            if key in self:
                if self[key] is recording:return
                # Replacement preserves the original dict insertion position.
                self._retire()
            else:
                stamp=getattr(recording,'_idle_stamp',None)
                if not isinstance(stamp,IdleStamp) or stamp.owner is not None or self._next>=2**64:
                    self._retire()
                else:
                    token=self._next;self._next+=1
                    # Register only while strong references own the cells.
                    self._entries[key]=(token,recording,stamp)
                    self._by_token[token]=(key,recording)
                    error=self._add(self.handle,token,ct.byref(stamp))
                    if error:
                        del self._entries[key];del self._by_token[token]
                        raise MemoryError('Native idle registration failed: '+str(error))
                    stamp.owner=self
                    self._unsupported+=int(not stamp.valid)
        super().__setitem__(key,recording)

    def __delitem__(self,key):
        if self.handle:
            token,recording,stamp=self._entries[key]
            error=self._drop(self.handle,token)
            if error:raise RuntimeError('Native idle removal failed: '+str(error))
            stamp.owner=None;self._unsupported-=int(not stamp.valid)
            del self._entries[key];del self._by_token[token]
        super().__delitem__(key)

    def pop(self,key,*default):
        if len(default)>1:raise TypeError('pop expected at most 2 arguments')
        if key not in self:
            if default:return default[0]
            raise KeyError(key)
        value=self[key];del self[key];return value

    def clear(self):
        # Preserve the native context for subsequent calls without borrowing
        # any stale cells while dict.clear releases record references.
        for key in list(self):del self[key]
        self.bound.value=float('inf')

    def update(self,*args,**kwargs):
        for key,value in dict(*args,**kwargs).items():self[key]=value

    def setdefault(self,key,default=None):
        if key not in self:self[key]=default
        return self[key]

    def popitem(self):
        if not self:raise KeyError('popitem(): dictionary is empty')
        key=next(reversed(self));return key,self.pop(key)

    def __ior__(self,other):self.update(other);return self

    def expired(self,now):
        if not self:return ()
        if (not self.handle or self._unsupported or type(now) not in (float,int)
                or type(now) is int and abs(now)>2**53):return reference_expired(self,now)
        # The bound can lag behind upward stamp updates. It can never be
        # later than a valid stamp; backward updates lower it immediately.
        if now-self.bound.value<=2:return ()
        tokens,count=ct.c_void_p(),ct.c_uint64()
        error=self._expired(self.handle,now,ct.byref(tokens),ct.byref(count))
        if error==1:return reference_expired(self,now)
        if error:raise RuntimeError('Native idle planning failed: '+str(error))
        if not count.value:return ()
        data=ct.string_at(tokens,count.value*8)
        return [self._by_token[token] for token in struct.unpack('<'+str(count.value)+'Q',data)]

    def __del__(self):
        if hasattr(self,'_entries'):self._retire()
