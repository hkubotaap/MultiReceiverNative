# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C length-prefixed IO on a duplicate of the existing private temporary file."""
import ctypes as ct
import os
import struct
from core.audio.listening_dsp import library


class NativeSpool:
    def __init__(self,dll,handle):self.dll,self.handle=dll,handle
    def check(self,error):
        if error:raise OSError(error,'Native temporary spool IO failed (Win32 '+str(error)+')')
    def append(self,data):
        data=bytes(data)
        struct.pack('<I',len(data))  # retain the existing length bound
        self.check(self.dll.listening_dsp_spool_append(self.handle,ct.c_char_p(data),len(data)))
    def peek(self):
        data,length,next_offset=ct.c_void_p(),ct.c_uint32(),ct.c_uint64()
        self.check(self.dll.listening_dsp_spool_peek(self.handle,ct.byref(data),ct.byref(length),ct.byref(next_offset)))
        try:return ct.string_at(data,length.value),next_offset.value
        finally:self.dll.listening_dsp_spool_release(data)
    def commit(self,next_offset):
        self.check(self.dll.listening_dsp_spool_commit(self.handle,next_offset))
        return self.stats()[0]
    def stats(self):
        result=(ct.c_uint64*4)()
        self.check(self.dll.listening_dsp_spool_stats(self.handle,result))
        return tuple(result)
    def close(self):
        if self.handle:
            handle,self.handle=self.handle,None
            self.dll.listening_dsp_spool_destroy(handle)
    def __del__(self):
        try:self.close()
        except Exception:pass


def create_spool(stream,reset_empty):
    if os.name!='nt':return None
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_spool_create'):return None
    import msvcrt
    try:
        stream.flush()
        handle=msvcrt.get_osfhandle(stream.fileno())
    except (OSError,ValueError,AttributeError):return None
    native=dll.listening_dsp_spool_create(handle,reset_empty)
    return NativeSpool(dll,native) if native else None
