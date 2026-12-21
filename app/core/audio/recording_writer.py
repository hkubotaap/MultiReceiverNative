# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native recording IO and PCM WAV finalization; paths and publication stay with CallRecording."""
import ctypes as ct
import os
import wave
from core.audio.listening_dsp import library


class NativeFile:
    def __init__(self,source,dll,handle,text):
        self.handle=None
        self.source,self.dll,self.text=source,dll,text
        self.handle=handle
    def __getattr__(self,name):return getattr(self.source,name)
    def check(self,error):
        if error:raise OSError(error,'Native recording IO failed (Win32 '+str(error)+')',self.source.name)
    def write(self,data):
        if self.source.closed:raise ValueError('write to closed file')
        if self.text:
            if not isinstance(data,str):raise TypeError('write() argument must be str')
            payload=data.replace('\n',os.linesep).encode('utf-8')
            size=len(data)
        else:payload=bytes(data);size=len(payload)
        self.check(self.dll.listening_dsp_file_write(self.handle,ct.c_char_p(payload),len(payload)))
        return size
    def seek(self,offset,whence=0):
        if self.source.closed:raise ValueError('seek of closed file')
        position=ct.c_uint64()
        self.check(self.dll.listening_dsp_file_seek(self.handle,offset,whence,ct.byref(position)))
        return position.value
    def tell(self):return self.seek(0,1)
    def flush(self):return self.source.flush()
    def close(self):
        if self.handle:
            handle,self.handle=self.handle,None
            self.dll.listening_dsp_file_destroy(handle)
        self.source.close()
    def __del__(self):
        try:self.close()
        except Exception:pass


def write_raw_burst(file, header, payload):
    """Preserve the four RAW operations, grouping native IO in one DLL call."""
    if isinstance(file,NativeFile) and not file.text and hasattr(file.dll,'listening_dsp_raw_append'):
        if file.source.closed:raise ValueError('seek of closed file')
        # Freeze mutable buffers before passing pointers while ctypes releases GIL.
        header,payload=bytes(header),bytes(payload)
        file.check(file.dll.listening_dsp_raw_append(file.handle,ct.c_char_p(header),len(header),
                                                    ct.c_char_p(payload),len(payload)))
    else:
        file.seek(0)
        file.write(header)
        file.seek(0,os.SEEK_END)
        file.write(payload)
    file.flush()


def native_file(source,text=False):
    if os.name!='nt':return source
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_file_create'):return source
    import msvcrt
    try:source.flush();handle=msvcrt.get_osfhandle(source.fileno())
    except (OSError,ValueError,AttributeError):return source
    native=dll.listening_dsp_file_create(handle)
    if not native:return source
    try:return NativeFile(source,dll,native,text)
    except BaseException:
        dll.listening_dsp_file_destroy(native)
        raise


class NativeWave:
    def __init__(self,file):self.file,self.closed,self.frames=file,False,0
    def setnchannels(self,n):
        if n!=1:raise wave.Error('Native recording WAV requires mono PCM')
    def setsampwidth(self,n):
        if n!=2:raise wave.Error('Native recording WAV requires PCM16')
    def setframerate(self,n):
        if n!=8000:raise wave.Error('Native recording WAV requires 8 kHz')
    def getnchannels(self):return 1
    def getsampwidth(self):return 2
    def getframerate(self):return 8000
    def getnframes(self):return self.frames
    def writeframes(self,data):
        if self.closed:raise ValueError('write to closed WAV')
        data=bytes(data)
        self.file.check(self.file.dll.listening_dsp_wav_write(self.file.handle,ct.c_char_p(data),len(data)))
        self.frames+=len(data)//2
    def close(self):
        if not self.closed:
            self.closed=True
            self.file.check(self.file.dll.listening_dsp_wav_finish(self.file.handle))
            self.file.flush()
    def __del__(self):
        try:self.close()
        except Exception:pass


def recording_wave(file):
    if isinstance(file,NativeFile) and hasattr(file.dll,'listening_dsp_wav_write'):return NativeWave(file)
    return wave.open(file,'wb')
