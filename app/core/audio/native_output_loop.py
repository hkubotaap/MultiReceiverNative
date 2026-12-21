# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native device execution thread; Python bridges prepared PCM and UI-independent status."""
import ctypes as ct
import math
import sys
import threading
import time
from core.audio.live_writer import native_parameters
from core.audio.output_control import WriteState
from core.audio.pcm_queue import NativePcmQueue,NativePcmBlock

_FIELDS=('stream_open_count','stream_reopen_count','write_calls','write_bytes','write_failures','underflow_count')


class Event(ct.Structure):
    _fields_=[('kind',ct.c_uint32),('action',ct.c_uint32),('error',ct.c_int32),('reserved',ct.c_uint32),
              ('bytes',ct.c_uint64),('state',WriteState),('duration',ct.c_double)]


class DeviceLoop:
    def __init__(self,sd,parameters,initial,retry,threshold):
        self.handle=None
        self._control_lock=threading.RLock()
        self.sd=sd
        self.dll=parameters[0]
        _,device,latency,flags,blocksize=parameters
        self.handle=self.dll.library_audio_loop_create(str(sd._libname),device,latency,flags,blocksize,
                        int(retry*1000),threshold,ct.byref(initial))
        if not self.handle:raise MemoryError('Cannot create native output loop')

    def stop(self):
        with self._control_lock:
            if self.handle:self.dll.library_audio_loop_stop(self.handle)
    def interrupt(self):
        with self._control_lock:
            if self.handle:self.dll.library_audio_loop_interrupt(self.handle)
    def close(self):
        with self._control_lock:
            handle,self.handle=self.handle,None
        if handle:self.dll.library_audio_loop_destroy(handle)
    def __del__(self):
        try:self.close()
        except Exception:pass

    def configure(self,parameters):
        dll,device,latency,flags,blocksize=parameters
        if dll is not self.dll:raise RuntimeError('Output loop DLL changed during playback')
        if self.dll.library_audio_loop_configure(self.handle,device,latency,flags,blocksize):
            raise RuntimeError('Invalid native output configuration')

    def process(self,pcm,handler):
        # pcm stays strongly referenced until C posts DONE or its thread exits.
        if isinstance(pcm,NativePcmBlock):
            if not pcm._lease:raise ValueError('Native PCM block is closed')
            pointer=pcm.pointer
        else:
            if type(pcm) is not bytes:pcm=bytes(pcm)
            pointer=ct.c_char_p(pcm)
        try:
            if self.dll.library_audio_loop_submit(self.handle,pointer,len(pcm)):
                return False
            while True:
                event=Event()
                status=self.dll.library_audio_loop_next(self.handle,ct.byref(event))
                if status==0:return False
                if status<0:raise RuntimeError('Native output notification failed')
                try:handler(event)
                except BaseException:
                    self.stop()
                    raise
                finally:self.dll.library_audio_loop_ack(self.handle)
                if event.kind==6:return True
        except BaseException:
            # Never release a submitted PCM lease while C can still read it.
            self.stop();self.close();raise


def run_native(worker,sd,default_adapter,retry,threshold):
    if (not default_adapter or worker.audio_stream is not None or '_wait_output_retry' in worker.__dict__
            or '_open_writer_stream' in worker.__dict__):return False
    if type(threshold) is not int or not -(2**63)<=threshold<2**63:return False
    if not math.isfinite(retry) or not 0<=retry<=0xfffffffe/1000:return False
    values=[getattr(worker,name) for name in _FIELDS]
    if any(type(n) is not int or not 0<=n<2**63 for n in values):return False
    try:parameters=native_parameters(sd,worker.device,worker.latency)
    except sd.PortAudioError:return False
    if parameters is None:return False
    dll=parameters[0]
    if not hasattr(dll,'library_audio_loop_create') or dll.library_audio_loop_event_size()!=ct.sizeof(Event):return False
    initial=WriteState(*values,0)
    try:loop=DeviceLoop(sd,parameters,initial,retry,threshold)
    except MemoryError:return False

    def refresh():
        with worker.condition:
            device,latency=worker.device,worker.latency
            worker._reopen_stream=False
        try:params=native_parameters(sd,device,latency)
        except sd.PortAudioError:return
        if params is None:raise RuntimeError('Output settings require restarting with the compatible adapter')
        loop.configure(params)

    def error_text(code):
        try:sd._check(code)
        except Exception as exc:return str(exc)
        return str(code)

    current_channels=set()
    def notification(event):
        if event.kind in (1,3,4):
            with worker.condition:
                for name,(field,_) in zip(_FIELDS,WriteState._fields_):setattr(worker,name,getattr(event.state,field))
                if event.kind==3:
                    worker._writing_channels.clear()
                    if worker.gain>0:
                        until=time.monotonic()+event.duration
                        for channel in current_channels:worker.played_until[channel]=until
        if event.kind==1:worker._note_output('opened '+worker._output_name())
        elif event.kind==2:
            if not worker.headless:print('Audio stream open failed: '+error_text(event.error),file=sys.stderr)
            refresh()
        elif event.kind==4:
            if not worker.headless:print('Audio write failed: '+error_text(event.error),file=sys.stderr)
        elif event.kind==5:refresh()
        elif event.kind==7:raise RuntimeError('Native output state failed: '+str(event.error))
        elif event.kind==3 and event.action&4 and not worker.headless:
            print('Audio output kept underflowing; reopening the audio stream.',file=sys.stderr)

    with worker.condition:
        worker._native_device_loop=loop
        worker.audio_stream=loop
        if worker.closed:loop.stop()
    try:
        while True:
            block=None
            with worker.condition:
                while not worker.prepared and not worker.closed and not worker.render_finished:worker.condition.wait()
                if worker.closed or not worker.prepared:break
                pcm,current_channels=(worker.prepared.take_native() if isinstance(worker.prepared,NativePcmQueue)
                                      else worker.prepared.popleft())
                if isinstance(pcm,NativePcmBlock):block=pcm
                worker._writing_channels=set(current_channels)
                reopen=worker._reopen_stream
                worker.condition.notify_all()
            try:
                if not pcm:continue
                if reopen:refresh()
                if not loop.process(pcm,notification):break
            except BaseException:
                loop.stop();loop.close();raise
            finally:
                if block is not None:block.close()
    finally:
        loop.stop();loop.close()
        with worker.condition:
            worker._native_device_loop=None
            worker.audio_stream=None
    return True
