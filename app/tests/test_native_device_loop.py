# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
import threading
import time
from unittest.mock import patch
import numpy as np
from core.audio.native_output_loop import DeviceLoop,Event
from core.audio.live_writer import native_parameters
from core.audio.output_control import WriteState
from core.audio.pcm_queue import pcm_queue
from test_live_writer_native import fake_sd
from test_native_output_transfer import wait_until
import std_t98_multi_audio_service as service


def setup():
    sd,fake=fake_sd()
    for name in ('test_fail_next_open','test_fail_next_write'):
        function=getattr(fake,name);function.argtypes=[ct.c_int];function.restype=None
    return sd,fake


def test_pa_execution_is_on_native_thread_and_retries():
    sd,fake=setup();fake.test_fail_next_open(-9999)
    output=service.AudioOutputWorker(2,None,True,1.)
    output.prepared.append((np.full(160,1234,np.int16).tobytes(),frozenset({3})))
    output.render_finished=True
    with patch.object(service,'sd',sd),patch.object(service,'AUDIO_RECOVERY_DELAY_SEC',0.):output._run()
    assert output.output_error is None and output.write_calls==1 and output.stream_open_count==1
    assert fake.test_value(0)==2 and fake.test_value(2)==1 and fake.test_value(3)==1
    assert fake.test_value(12)!=threading.get_native_id()
    assert fake.test_value(12)==fake.test_value(13)==fake.test_value(14)
    assert set(output.played_until)=={3}


def test_native_write_failure_and_underflow_state():
    sd,fake=setup();fake.test_fail_next_write(-9999)
    output=service.AudioOutputWorker(2,None,True,1.)
    output.prepared.extend([(bytes(320),frozenset({3})),(bytes(320),frozenset({4}))]);output.render_finished=True
    with patch.object(service,'sd',sd),patch.object(service,'AUDIO_RECOVERY_DELAY_SEC',0.):output._run()
    assert output.output_error is None
    assert (output.write_failures,output.write_calls,output.stream_open_count,output.stream_reopen_count)==(1,1,2,1)
    assert set(output.played_until)=={4}
    sd,fake=setup();fake.test_configure(0,0,-9980)
    output=service.AudioOutputWorker(2,None,True,1.)
    output.prepared.extend([(bytes(320),frozenset({3}))]*4);output.render_finished=True
    with patch.object(service,'sd',sd),patch.object(service,'AUDIO_UNDERFLOW_RECOVERY_THRESHOLD',3):output._run()
    assert output.output_error is None
    assert (output.write_calls,output.underflow_count,output.stream_open_count,output.stream_reopen_count)==(4,4,2,1)
    assert fake.test_value(3)==2


def test_native_loop_idle_stop_and_bridge_exception_lifetime():
    sd,fake=setup()
    output=service.AudioOutputWorker(2,None,True,1.)
    with patch.object(service,'sd',sd):
        output.thread.start()
        wait_until(lambda:isinstance(getattr(output,'_native_device_loop',None),DeviceLoop))
        output.close()
    assert not output.thread.is_alive() and fake.test_value(0)==0 and output.output_error is None
    sd,fake=setup();parameters=native_parameters(sd,2,None)
    loop=DeviceLoop(sd,parameters,WriteState(),0.,3)
    queue=pcm_queue();queue.append(bytes(320));block=queue.take_native()
    def fail(event):raise RuntimeError('bridge failure')
    try:loop.process(block,fail)
    except RuntimeError as exc:assert str(exc)=='bridge failure'
    else:raise AssertionError('bridge exception was suppressed')
    assert loop.handle is None and fake.test_value(2)==0 and fake.test_value(3)==1
    block.close();loop.close()


def test_speaker_change_after_open_precedes_pcm_write():
    sd,fake=setup();parameters=native_parameters(sd,2,None)
    loop=DeviceLoop(sd,parameters,WriteState(),0.,3)
    seen=[]
    def notice(event):
        seen.append(event.kind)
        if event.kind==1 and seen.count(1)==1:
            loop.configure(native_parameters(sd,5,None));loop.interrupt()
    pcm=np.full(160,4321,np.int16).tobytes()
    try:assert loop.process(pcm,notice)
    finally:loop.close()
    assert seen.count(1)==2 and seen.count(3)==1
    assert fake.test_value(6)==5 and fake.test_value(2)==1 and fake.test_value(3)==2
    expected=2166136261
    for byte in pcm:expected=((expected^byte)*16777619)&0xffffffff
    assert fake.test_value(8)==expected


if __name__=='__main__':
    test_pa_execution_is_on_native_thread_and_retries()
    test_native_write_failure_and_underflow_state()
    test_native_loop_idle_stop_and_bridge_exception_lifetime()
    test_speaker_change_after_open_precedes_pcm_write()
    print('native device thread: IDs, open retry, failure, underflow, idle stop, exception cleanup: passed; no hardware opened')
