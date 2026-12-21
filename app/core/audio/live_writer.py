# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Blocking C PortAudio writer using the same DLL and parameter resolution as sounddevice."""
import ctypes as ct
import threading
from pathlib import Path
from core.audio.library_audio import library


class NativeUnavailable(RuntimeError):
    pass


class NativeWriter:
    def __init__(self,sounddevice,dll,device,latency,flags,blocksize):
        self.handle=None
        self.sounddevice,self.dll=sounddevice,dll
        error=ct.c_int()
        self.handle=dll.library_audio_writer_create(str(sounddevice._libname),device,latency,
                                                    flags,blocksize,ct.byref(error))
        if not self.handle:
            if error.value==-20000:raise NativeUnavailable('Cannot create native PortAudio writer')
            sounddevice._check(error.value,'Error opening output stream')
            raise RuntimeError('Native output stream was not created')

    def write(self,data):
        if not self.handle:raise self.sounddevice.PortAudioError('Stream is closed')
        from core.audio.pcm_queue import NativePcmBlock
        if isinstance(data,NativePcmBlock):
            if not data._lease:raise ValueError('Native PCM block is closed')
            pointer=data.pointer
        else:
            if type(data) is not bytes:data=bytes(data)
            pointer=ct.c_char_p(data)
        if len(data)%2:raise ValueError('len(data) not divisible by samplesize')
        result=self.dll.library_audio_writer_write(self.handle,pointer,len(data))
        if result==-9980:return True
        self.sounddevice._check(result)
        return False

    def close(self):
        if self.handle:
            handle,self.handle=self.handle,None
            self.dll.library_audio_writer_destroy(handle)

    def __del__(self):
        try:self.close()
        except Exception:pass


def native_parameters(sounddevice,device,latency):
    cls=getattr(sounddevice,'RawOutputStream',None)
    if (getattr(cls,'__module__',None)!='sounddevice' or getattr(cls,'__name__',None)!='RawOutputStream'
            or not hasattr(sounddevice,'_libname') or not hasattr(sounddevice,'_get_stream_parameters')):
        return None
    manifest=Path(__file__).with_name('native')/'library_audio.json'
    if not manifest.is_file():return None
    dll=library()
    if not hasattr(dll,'library_audio_writer_create'):return None
    parameters,dtype,samplesize,rate=sounddevice._get_stream_parameters('output',device,1,'int16',latency,None,48000)
    if parameters.hostApiSpecificStreamInfo!=sounddevice._ffi.NULL:return None
    settings=sounddevice.default
    blocksize=settings.blocksize
    if type(blocksize) is not int or not 0<=blocksize<=0xffffffff:return None
    flags=(int(bool(settings.clip_off))|int(bool(settings.dither_off))<<1
           |int(bool(settings.never_drop_input))<<2|int(bool(settings.prime_output_buffers_using_stream_callback))<<3)
    return dll,int(parameters.device),float(parameters.suggestedLatency),flags,blocksize


def open_native(sounddevice,device,latency):
    parameters=native_parameters(sounddevice,device,latency)
    if parameters is None:return None
    dll,device,latency,flags,blocksize=parameters
    try:
        return NativeWriter(sounddevice,dll,device,latency,flags,blocksize)
    except NativeUnavailable:
        return None


class NativeRetry:
    def __init__(self,dll,handle):self.dll,self.handle=dll,handle
    def set(self):
        if self.dll.library_audio_retry_signal(self.handle):raise RuntimeError('Retry signal failed')
    def clear(self):
        if self.dll.library_audio_retry_reset(self.handle):raise RuntimeError('Retry reset failed')
    def wait(self,seconds=None):
        milliseconds=0xffffffff if seconds is None else min(0xfffffffe,max(0,int(seconds*1000)))
        result=self.dll.library_audio_retry_wait(self.handle,milliseconds)
        if result<0:raise RuntimeError('Retry wait failed')
        return bool(result)
    def is_set(self):return self.wait(0)
    def __del__(self):
        handle=getattr(self,'handle',None)
        if handle:
            self.handle=None;self.dll.library_audio_retry_destroy(handle)


def retry_control():
    manifest=Path(__file__).with_name('native')/'library_audio.json'
    if manifest.is_file():
        dll=library()
        if hasattr(dll,'library_audio_retry_create'):
            handle=dll.library_audio_retry_create()
            if handle:return NativeRetry(dll,handle)
    return threading.Event()
