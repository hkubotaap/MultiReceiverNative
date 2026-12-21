# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Optional native byte-stream framing; sockets and transport policy stay Python."""
from collections import deque
import ctypes as ct
import errno
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import struct


@lru_cache(maxsize=1)
def library():
    folder=Path(__file__).parents[2]/'core'/'audio'/'native'
    manifest=folder/'ipc_framing.json'
    if os.name!='nt' or not manifest.is_file():return None
    data=json.loads(manifest.read_text(encoding='utf-8'));name=data['library']
    if data.get('abi')!=1 or Path(name).name!=name or Path(name).suffix.lower()!='.dll':
        raise ValueError('Invalid native IPC framing manifest')
    path=folder/name
    if hashlib.sha256(path.read_bytes()).hexdigest()!=data['sha256']:
        raise ValueError('Native IPC framing hash mismatch')
    dll=ct.CDLL(str(path));dll.ipc_framing_abi.argtypes=[];dll.ipc_framing_abi.restype=ct.c_uint32
    if dll.ipc_framing_abi()!=1:raise ValueError('Unsupported native IPC framing ABI')
    dll.ipc_framing_create.argtypes=[ct.c_uint32];dll.ipc_framing_create.restype=ct.c_void_p
    dll.ipc_framing_destroy.argtypes=[ct.c_void_p];dll.ipc_framing_destroy.restype=None
    dll.ipc_framing_commit.argtypes=[ct.c_void_p];dll.ipc_framing_commit.restype=None
    dll.ipc_framing_storage.argtypes=[ct.c_void_p];dll.ipc_framing_storage.restype=ct.c_uint64
    dll.ipc_framing_feed.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64,
        ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64),ct.POINTER(ct.c_uint64)]
    dll.ipc_framing_feed.restype=ct.c_int
    return dll


class ReceiveBuffer:
    def __init__(self,dll,limit):
        self.handle=None;self.dll=dll;self.ready=deque();self.error=None;self.buffered=0
        handle=dll.ipc_framing_create(limit)
        if not handle:raise MemoryError('Native IPC framing allocation failed')
        self.handle=handle
    def __iadd__(self,chunk):
        if self.error:return self
        data=bytes(chunk);wire,positions=ct.c_void_p(),ct.c_void_p();count,complete=ct.c_uint64(),ct.c_uint64()
        error=self.dll.ipc_framing_feed(self.handle,ct.c_char_p(data),len(data),ct.byref(wire),
            ct.byref(positions),ct.byref(count),ct.byref(complete))
        self.buffered+=len(data)
        if count.value:
            # Borrow the context only during copying. Returned packets own bytes;
            # later feed/compaction/destruction cannot change delivered payloads.
            view=memoryview((ct.c_ubyte*complete.value).from_address(wire.value)).cast('B')
            descriptors=ct.string_at(positions,count.value*16)
            self.ready.extend(bytes(view[offset:offset+size]) for offset,size in struct.iter_unpack('<QQ',descriptors))
            del view
        self.dll.ipc_framing_commit(self.handle)
        if error==1:self.error=OSError(errno.EMSGSIZE,'framed message too large')
        elif error==2:self.error=MemoryError('Native IPC framing allocation failed')
        elif error:self.error=ValueError('Invalid native IPC framing state')
        return self
    def pop_message(self):
        if self.ready:
            message=self.ready.popleft();self.buffered-=len(message)+4;return message
        if self.error:raise self.error
        return None
    def __len__(self):return self.buffered
    def __del__(self):
        handle=getattr(self,'handle',None)
        if handle:
            self.handle=None;self.dll.ipc_framing_destroy(handle)


def receive_buffer(limit):
    dll=library()
    if dll is None or type(limit) is not int or not 0<=limit<=0xffffffff:return bytearray()
    return ReceiveBuffer(dll,limit)
