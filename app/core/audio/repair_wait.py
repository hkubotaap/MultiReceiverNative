# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Serialized repair-deadline registry; Python retains all recording references."""
import ctypes as ct
import struct
from core.audio.listening_dsp import library


class RepairWait:
    def __init__(self,native=True):
        self.handle=None;self.dll=None
        self._groups={};self._ids={};self._tokens={};self._next=0
        dll=library() if native else None
        if dll is not None and hasattr(dll,'listening_dsp_repair_wait_create'):
            handle=dll.listening_dsp_repair_wait_create()
            if not handle:raise MemoryError('Repair wait allocation failed')
            self.dll=dll;self.handle=handle
            # These operations never wait or invoke Python. Retain the GIL so
            # opaque-token mutations and Python reference ownership stay serial.
            self._add=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.c_uint64,ct.c_uint64,ct.c_double)(
                ct.cast(dll.listening_dsp_repair_wait_add,ct.c_void_p).value)
            self._drop=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.c_uint64)(
                ct.cast(dll.listening_dsp_repair_wait_drop,ct.c_void_p).value)
            self._expire=ct.PYFUNCTYPE(ct.c_int,ct.c_void_p,ct.c_double,ct.c_uint32,
                                      ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64))(
                ct.cast(dll.listening_dsp_repair_wait_expire,ct.c_void_p).value)

    def _reference(self):
        if self.handle:
            handle,self.handle=self.handle,None
            self.dll.listening_dsp_repair_wait_destroy(handle)

    def add(self,identity,at,recording):
        if self.handle and (type(at) not in (float,int) or type(at) is int and abs(at)>2**53
                            or self._next>=2**64):self._reference()
        token=self._next;self._next+=1
        new=identity not in self._groups
        if new:self._groups[identity]={};self._ids[identity]=token
        self._groups[identity][token]=(at,recording);self._tokens[token]=identity
        if self.handle:
            error=self._add(self.handle,self._ids[identity],token,at)
            if error:
                del self._groups[identity][token];del self._tokens[token]
                if new:del self._groups[identity];del self._ids[identity]
                raise MemoryError('Native repair registration failed: '+str(error))

    def pop(self,identity,default=None):
        records=self._groups.get(identity)
        if records is None:return default
        if self.handle:
            error=self._drop(self.handle,self._ids[identity])
            if error:raise RuntimeError('Native repair removal failed: '+str(error))
        del self._groups[identity];del self._ids[identity]
        for token in records:del self._tokens[token]
        return list(records.values())

    def expire(self,cutoff,limit=256):
        if not self._groups:return
        if self.handle and (type(cutoff) not in (float,int)
                or type(cutoff) is int and abs(cutoff)>2**53
                or type(limit) is not int or not 0<=limit<=0xffffffff):self._reference()
        if self.handle:
            removed,count=ct.c_void_p(),ct.c_uint64()
            error=self._expire(self.handle,cutoff,limit,ct.byref(removed),ct.byref(count))
            if error:raise RuntimeError('Native repair expiry failed: '+str(error))
            if not count.value:return
            data=ct.string_at(removed,count.value*8)
            tokens=struct.unpack('<'+str(count.value)+'Q',data)
        else:
            tokens=[];survivors=[]
            for identity,records in self._groups.items():
                alive=False
                for token,(at,recording) in records.items():
                    if at>=cutoff:alive=True
                    else:tokens.append(token)
                if alive:survivors.append(identity)
            for identity in survivors[:max(0,len(survivors)-limit)]:
                tokens.extend(token for token,(at,_) in self._groups[identity].items() if at>=cutoff)
        for token in tokens:
            identity=self._tokens.pop(token)
            records=self._groups[identity];del records[token]
            if not records:del self._groups[identity];del self._ids[identity]

    def snapshot(self):return {identity:list(records.values()) for identity,records in self._groups.items()}
    def __len__(self):return len(self._groups)
    def __del__(self):
        if getattr(self,'handle',None):self._reference()
