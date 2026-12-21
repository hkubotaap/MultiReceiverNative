# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Trace/exception lifetime parity for the closed-repair C coordinator."""
import sys
from types import SimpleNamespace
from unittest.mock import patch
import contextlib
import tempfile
from pathlib import Path
from core.audio import repair_execution as target
from core.audio.repair_packet import builder
from test_repair_output_native import make_recording


def exercise(native, failure=None, waited=True):
    events=[]
    def step(name,*args):
        events.append((name,*args))
        if failure==name:raise ValueError(name+" failure")
    class Manager:
        def __init__(self,name,value=None):self.name=name;self.value=self if value is None else value
        def __enter__(self):step("enter "+self.name);return self.value
        def __exit__(self,typ,value,tb):
            events.append(("exit "+self.name,typ.__name__ if typ else None,type(sys.exception()).__name__ if sys.exception() else None))
            if failure=="exit "+self.name or failure=="loop and close" and self.name=="outputs":raise OSError("close failure")
        def check(self):step("check")
        def stage(self,path):step("stage",path);return path+".tmp"
    class Reader:
        def read(self,n):step("read",n);return b"header"
    class Output:
        def setnchannels(self,n):step("channels",n)
        def setsampwidth(self,n):step("width",n)
        def setframerate(self,n):step("rate",n)
    class Decoder:
        def __init__(self,*,agc_gain):step("decoder",agc_gain)
        def __setattr__(self,name,value):step("decoder attr",name,value)
    class Job:
        def __init__(self,*args):step("job",args[1],args[2])
        @property
        def waited(self):step("waited");return waited
    def wave_frames(path):step("samples",path);return 640
    def run_loop(source,raw,metadata,output,job,decoder,key,settings,packet):
        step("loop",key,settings.copy())
        if failure=="loop and close":raise ValueError("body failure")
        if failure=="interrupt":raise KeyboardInterrupt("interrupted")
    def publish(*args):step("publish");return True
    api=SimpleNamespace(ExitStack=contextlib.ExitStack,SourceSnapshot=lambda paths:Manager("snapshot"),
        StageFiles=lambda:Manager("stages"),wave_frames=wave_frames,VoicePlayback=Decoder,gain=1.2,
        raw_source=lambda path:Manager("raw",Reader()),text_source=lambda path:Manager("text",object()),
        repair_outputs=lambda *args:Manager("outputs",(object(),Output())),RepairJob=Job,run_loop=run_loop,
        publish=publish)
    options={"listen_preserve_audio":True,"engine":"selected"}
    result=None;error=None
    try:
        with patch.object(target,"bindings",return_value=api):
            result=target.run(("raw","edu","wav"),12345,options,None,native=native)
    except BaseException as exc:
        error=[]
        while exc:
            error.append((type(exc).__name__,str(exc)));exc=exc.__context__
    assert options["listen_preserve_audio"] is True
    return result,error,events


def test_coordinator_trace_errors_and_no_reference_replay():
    assert hasattr(target.metadata_json.library(),"repair_execute")
    cases=[None,"enter snapshot","enter stages","samples","decoder","stage","enter raw","enter text","enter outputs",
           "read","job","channels","width","rate","loop","exit outputs","exit text","exit raw","waited","check","publish","exit stages","exit snapshot","loop and close","interrupt"]
    for failure in cases:
        expected=exercise(False,failure)
        with patch.object(target,"reference",side_effect=AssertionError("native reference replay")):
            actual=exercise(True,failure)
        assert actual==expected,(failure,actual,expected)
    assert exercise(True,waited=False)==exercise(False,waited=False)


def test_real_default_and_koeori_execution_matches_reference():
    from core.audio.recording_repair import repair_key_waiting_wav
    run=target.run
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            result=[]
            for native in (False,True):
                root=Path(folder)/(engine+str(native));root.mkdir();paths=make_recording(root)
                def selected(*args):return run(*args,native=native)
                with patch.object(target,"run",selected):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert not list(root.glob("*.tmp"))
                result.append(tuple(p.read_bytes() for p in paths))
            assert result[0]==result[1],engine


def test_missing_extension_selects_reference_before_work():
    for module in (None,object()):
        with patch.object(target.metadata_json,"library",return_value=module):
            with patch.object(target,"reference",return_value=False) as reference:
                assert target.run((None,None,None),12345,{},None) is False
                reference.assert_called_once()


def test_success_and_setup_failure_release_execution_arguments():
    import wave
    with tempfile.TemporaryDirectory() as folder:
        paths=make_recording(Path(folder));packet=builder();options={"speaker_agc":False,"noise_suppression":False}
        module=target.metadata_json.library();api=target.bindings()
        module.repair_execute(paths,12345,options,packet,api)
        watched=(paths,options,packet,api)+paths
        before=[sys.getrefcount(value) for value in watched]
        for _ in range(30):assert module.repair_execute(paths,12345,options,packet,api)
        assert [sys.getrefcount(value) for value in watched]==before
        paths[2].write_bytes(b"invalid WAV")
        for _ in range(100):
            try:module.repair_execute(paths,12345,options,packet,api)
            except wave.Error:pass
            else:raise AssertionError("invalid WAV accepted")
        assert [sys.getrefcount(value) for value in watched]==before


def test_existing_handled_exception_is_restored():
    try:
        raise LookupError("outer handled error")
    except LookupError as outer:
        before=sys.exception()
        assert exercise(True)==exercise(False)
        assert exercise(True,"loop and close")==exercise(False,"loop and close")
        assert sys.exception() is before is outer


if __name__=="__main__":
    test_coordinator_trace_errors_and_no_reference_replay()
    test_real_default_and_koeori_execution_matches_reference()
    test_missing_extension_selects_reference_before_work()
    test_success_and_setup_failure_release_execution_arguments()
    test_existing_handled_exception_is_restored()
    print("repair coordinator: trace/exception chaining, close order, no replay and exact default/Koeori repair passed")
