# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
import gc
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import weakref
import time
import numpy as np
from core.audio import live_writer
import std_t98_multi_audio_service as service


class PortAudioError(Exception):pass


def fake_sd():
    path=Path(__file__).resolve().parents[2]/'native_ui/build/test_portaudio.dll'
    fake=ct.CDLL(str(path))
    fake.test_reset.argtypes=[];fake.test_reset.restype=None
    fake.test_configure.argtypes=[ct.c_int,ct.c_int,ct.c_int];fake.test_configure.restype=None
    fake.test_value.argtypes=[ct.c_uint];fake.test_value.restype=ct.c_uint32
    fake.test_reset()
    cls=type('RawOutputStream',(),{'__module__':'sounddevice'})
    def check(code,*args):
        if code:raise PortAudioError(code)
    requested=[]
    def parameters(*args):
        requested.append(args)
        return SimpleNamespace(hostApiSpecificStreamInfo=None,device=2 if args[1] is None else args[1],suggestedLatency=.125), 'int16', 2, 48000
    sd=SimpleNamespace(_libname=str(path),RawOutputStream=cls,_check=check,PortAudioError=PortAudioError,
        _ffi=SimpleNamespace(NULL=None),_get_stream_parameters=parameters,
        default=SimpleNamespace(blocksize=256,clip_off=False,dither_off=True,never_drop_input=False,
                                prime_output_buffers_using_stream_callback=False),requests=requested)
    return sd,fake


def test_native_open_pcm_underflow_and_close():
    sd,fake=fake_sd()
    writer=live_writer.open_native(sd,None,'high')
    assert isinstance(writer,live_writer.NativeWriter)
    assert sd.requests==[('output',None,1,'int16','high',None,48000)]
    assert [fake.test_value(i) for i in (5,6,7,9,11)]==[2,2,1,256,125000]
    pcm=np.arange(-80,80,dtype=np.int16).tobytes()
    assert writer.write(pcm) is False
    value=2166136261
    for byte in pcm:value=((value^byte)*16777619)&0xffffffff
    assert fake.test_value(8)==value and fake.test_value(4)==160
    fake.test_configure(0,0,-9980);assert writer.write(pcm) is True
    fake.test_configure(0,0,-9999)
    try:writer.write(pcm)
    except PortAudioError as exc:assert exc.args==(-9999,)
    else:raise AssertionError('device failure was suppressed')
    try:writer.write(b'x')
    except ValueError:pass
    else:raise AssertionError('odd PCM length was accepted')
    writer.close();writer.close();assert fake.test_value(3)==1
    try:writer.write(pcm)
    except PortAudioError:pass
    else:raise AssertionError('closed writer was used')


def test_open_fail_start_fail_fallback_and_gc():
    sd,fake=fake_sd()
    for open_code,start_code,closes in ((-9999,0,0),(0,-9997,1)):
        fake.test_reset();fake.test_configure(open_code,start_code,0)
        try:live_writer.open_native(sd,2,None)
        except PortAudioError as exc:assert exc.args==(open_code or start_code,)
        else:raise AssertionError('open/start failure was suppressed')
        assert fake.test_value(3)==closes
    fake.test_reset()
    writer=live_writer.open_native(sd,2,None);reference=weakref.ref(writer)
    del writer;gc.collect();assert reference() is None and fake.test_value(3)==1
    sd._get_stream_parameters=lambda *args:(SimpleNamespace(hostApiSpecificStreamInfo=123),None,None,None)
    assert live_writer.open_native(sd,2,None) is None
    assert live_writer.open_native(SimpleNamespace(),None,None) is None


def test_service_failure_reopens_and_only_success_lights():
    sd,fake=fake_sd();fake.test_configure(0,0,-9999)
    output=service.AudioOutputWorker(None,None,True,1.)
    output.prepared.extend([(bytes(320),frozenset({7})),(bytes(320),frozenset({8}))])
    output.render_finished=True
    with patch.object(service,'sd',sd),patch.object(output,'_wait_output_retry',side_effect=lambda:fake.test_configure(0,0,0)):
        output._run()
    assert output.output_error is None
    assert (output.write_failures,output.write_calls,output.stream_open_count,output.stream_reopen_count)==(1,1,2,1)
    assert set(output.played_until)=={8}
    assert fake.test_value(0)==2 and fake.test_value(3)==2


def test_service_underflow_and_speaker_reopen():
    sd,fake=fake_sd();fake.test_configure(0,0,-9980)
    output=service.AudioOutputWorker(2,None,True,1.)
    count=service.AUDIO_UNDERFLOW_RECOVERY_THRESHOLD+1
    output.prepared.extend([(bytes(320),frozenset({2}))]*count)
    output.render_finished=True
    with patch.object(service,'sd',sd):output._run()
    assert output.output_error is None and output.underflow_count==count
    assert output.stream_open_count==2 and fake.test_value(3)==2
    sd,fake=fake_sd()
    output=service.AudioOutputWorker(5,None,True,1.)
    output.audio_stream=live_writer.open_native(sd,2,None)
    output.stream_open_count=1;output._reopen_stream=True
    output.prepared.append((bytes(320),frozenset({5})));output.render_finished=True
    with patch.object(service,'sd',sd):output._run()
    assert output.output_error is None and fake.test_value(6)==5
    assert output.stream_reopen_count==1 and fake.test_value(3)==2


def test_service_open_retry_and_native_threaded_output():
    sd,fake=fake_sd();fake.test_configure(-9999,0,0)
    with patch.object(service,'sd',sd),patch.object(service.time,'sleep',side_effect=lambda _:fake.test_configure(0,0,0)):
        writer=service._open_audio_stream_with_retry(None,None,True)
    assert isinstance(writer,live_writer.NativeWriter) and fake.test_value(0)==2
    writer.close();assert fake.test_value(3)==1
    sd,fake=fake_sd()
    output=service.AudioOutputWorker(None,None,True,1.)
    output.prefill_frames=1
    output.enqueue(3,np.full(3840,1000,np.int16).tobytes())
    with patch.object(service,'sd',sd):
        output.start()
        try:
            deadline=time.monotonic()+3.
            while output.write_calls<1 and time.monotonic()<deadline:time.sleep(.005)
            assert output.write_calls==1 and output.output_error is None
            assert output.render_error is None and 3 in output.snapshot_playing()
        finally:output.close()
    assert not output.thread.is_alive() and not output.render_thread.is_alive()
    assert fake.test_value(2)==1 and fake.test_value(3)==1


if __name__=='__main__':
    test_native_open_pcm_underflow_and_close()
    test_open_fail_start_fail_fallback_and_gc()
    test_service_failure_reopens_and_only_success_lights()
    test_service_underflow_and_speaker_reopen()
    test_service_open_retry_and_native_threaded_output()
    print('native fake PortAudio: PCM, parameters, errors, underflow, speaker reopen, GC: passed; no hardware opened')
