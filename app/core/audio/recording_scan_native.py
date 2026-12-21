# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Read-only native snapshot; unsupported Windows entries retain scandir semantics."""
import ctypes as ct
import os
import struct
from core.audio.listening_dsp import library
_HEADER=struct.Struct('<QQII')
_EPOCH=116444736000000000


def directory(path,ext):
    path=os.fspath(path)
    if not isinstance(path,str) or not isinstance(ext,str) or not path or '\0' in path or '\0' in ext:return None
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_scan_directory'):return None
    data,length,error=ct.c_void_p(),ct.c_uint64(),ct.c_uint32()
    if dll.listening_dsp_scan_directory(path,ext,ct.byref(data),ct.byref(length),ct.byref(error)):return None
    try:packed=ct.string_at(data,length.value) if length.value else b''
    finally:dll.listening_dsp_scan_release(data)
    rows=[];offset=0
    while offset<len(packed):
        size,ticks,name_size,kind=_HEADER.unpack_from(packed,offset);offset+=_HEADER.size
        name=packed[offset:offset+name_size].decode('utf-8');offset+=name_size
        rows.append((name,size,(ticks-_EPOCH)*100,bool(kind)))
    return rows,error.value
