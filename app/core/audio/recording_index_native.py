# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native index IO and settled-directory decisions; Python retains JSON migrations and maps."""
import ctypes as ct
import json
import os
from core.audio.listening_dsp import library
_EPOCH=116444736000000000


def backend(path,symbol):
    path=os.fspath(path)
    if not isinstance(path,str) or not path or '\0' in path:return None,None
    dll=library()
    if dll is None or not hasattr(dll,symbol):return None,None
    return dll,os.path.abspath(path)


def load_index(path):
    dll,path=backend(path,'listening_dsp_index_read')
    if dll is None:return False,None
    data,length=ct.c_void_p(),ct.c_uint64()
    error=dll.listening_dsp_index_read(path,ct.byref(data),ct.byref(length))
    if error:raise ct.WinError(error)
    try:payload=ct.string_at(data,length.value) if length.value else b''
    finally:dll.listening_dsp_index_release(data)
    # Decode explicitly: json.loads(bytes) would silently accept a UTF-8 BOM,
    # unlike the existing open(encoding='utf-8') path.
    return True,json.loads(payload.decode('utf-8'))


def save_index(path,data):
    dll,path=backend(path,'listening_dsp_index_save')
    if dll is None:return None
    payload=json.dumps(data,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    error=dll.listening_dsp_index_save(path,ct.c_char_p(payload),len(payload))
    if error:raise ct.WinError(error)
    return True


def folder_stamp(path):
    dll,path=backend(path,'listening_dsp_folder_stamp')
    if dll is None:return None
    ticks=ct.c_uint64();error=dll.listening_dsp_folder_stamp(path,ct.byref(ticks))
    return (None,error) if error else ((ticks.value-_EPOCH)*100,0)


def reusable(now,stamp,settle,cached):
    values=(now,stamp,settle,stamp if cached is None else cached[0])
    if any(type(n) is not int or not -(2**63)<=n<2**63 for n in values):return None
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_cache_reuse'):return None
    return bool(dll.listening_dsp_cache_reuse(*values[:3],cached is not None,values[3]))
