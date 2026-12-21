# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native sequential RAW bytes, retaining BufferedReader and repair validation."""
import ctypes as ct
import io
from core.audio.listening_dsp import library


class Reader(io.RawIOBase):
    def __init__(self,source,dll):
        import msvcrt
        super().__init__()
        self.handle=None;self.source=source;self.dll=dll
        handle=dll.listening_dsp_file_create(msvcrt.get_osfhandle(source.fileno()))
        if not handle:raise OSError('Cannot duplicate repair RAW handle')
        self.handle=handle
    def readable(self):return True
    def readinto(self,buffer):
        if self.closed:raise ValueError('read of closed repair RAW')
        view=memoryview(buffer)
        if view.readonly:raise TypeError('readinto requires a writable buffer')
        view=view.cast('B')
        output=(ct.c_ubyte*len(view)).from_buffer(view)
        count=ct.c_uint64()
        error=self.dll.listening_dsp_file_read(self.handle,output,len(view),ct.byref(count))
        if error:raise ct.WinError(error)
        return count.value
    def close(self):
        if self.closed:return
        handle=getattr(self,'handle',None);self.handle=None
        try:
            if handle:self.dll.listening_dsp_file_destroy(handle)
        finally:
            try:
                source=getattr(self,'source',None)
                if source is not None:source.close()
            finally:super().close()


def raw_source(path):
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_file_read'):return path.open('rb')
    source=path.open('rb',buffering=0)
    try:raw=Reader(source,dll)
    except BaseException:
        source.close()
        raise
    try:return io.BufferedReader(raw,buffer_size=65536)
    except BaseException:
        raw.close()
        raise


def text_source(path):
    raw=raw_source(path)
    try:return io.TextIOWrapper(raw,encoding='utf-8',newline=None)
    except BaseException:
        raw.close()
        raise
