# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Trace and complete-repair parity for the native iteration bridge."""
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from core.audio import repair_loop as target
from test_repair_output_native import make_recording


def execute(native, failure=None):
    events=[]
    class Job:
        index=0
        def capture(self,previous):events.append(("capture",previous))
        def complete_frame(self):self.index+=1;events.append(("complete",self.index))
        def check(self,tail):
            events.append(("check",tail))
            if failure=="check":raise ValueError("end failure")
    class Output:
        def writeframesraw(self,pcm):
            events.append(("pcm",pcm))
            if failure=="pcm_write":raise OSError("pcm failure")
    class Metadata:
        def write(self,text):
            events.append(("metadata",text))
            if failure=="metadata_write":raise OSError("metadata failure")
    class Decoder:
        recording_actions=["PLAY"]
        last_reason="Playing"
        def decode(self,packet,key,settings):
            events.append(("decode",packet,key,settings))
            if failure=="decode":raise RuntimeError("decoder failure")
            self.recording_actions=["UNAVAILABLE"] if failure=="unavailable" else ["PLAY"]
            return np.arange(639 if failure=="short_pcm" else 640,dtype=np.int16),None
    def packet(index,payload,row,secret):
        events.append(("packet",index,payload,row.copy(),secret))
        if failure=="packet":raise ValueError("packet failure")
        return index
    rows=[{"type":"header","unknown":[True,None]},
          {"type":"frame","F":0},
          {"type":"frame","F":True,"playback":{"reason":"Key required"}},
          {"type":"frame","F":1.0,"capture_playback":None,"playback":{"reason":"Key required"}},
          {"type":"frame","F":1,"capture_playback":{"reason":"Call state pending"},"unknown":{"x":42}},
          {"type":"frame","F":"1"}]
    lines=[" \t\n"]+[json.dumps(row)+"\n" for row in rows]
    if failure=="invalid_json":lines.insert(4,"{broken\n")
    if failure=="invalid_root":lines.insert(4,"[]\n")
    def source():
        for i,line in enumerate(lines):
            if failure=="source" and i==4:raise OSError("input failure")
            yield line
    raw=io.BytesIO(b"a"*(35 if failure=="truncated" else 108))
    error=None
    try:
        target.run(source(),raw,Metadata(),Output(),Job(),Decoder(),12345,{"engine":"selected"},packet,native=native)
    except Exception as exc:error=(type(exc).__name__,str(exc))
    return events,raw.tell(),error


def test_native_trace_and_error_order_match_reference():
    assert hasattr(target.metadata_json.library(),"repair_loop")
    cases=[None,"check","pcm_write","metadata_write","decode","packet","unavailable","short_pcm","invalid_json","invalid_root","source","truncated"]
    for failure in cases:
        expected=execute(False,failure)
        with patch.object(target,"reference",side_effect=AssertionError("native replayed reference")):
            actual=execute(True,failure)
        assert actual==expected,failure
        assert (actual[2] is None)==(failure is None)


def test_real_default_and_koeori_loop_bytes_match():
    from core.audio.recording_repair import repair_key_waiting_wav
    run=target.run
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            results=[]
            for native in (False,True):
                root=Path(folder)/(engine+str(native));root.mkdir();paths=make_recording(root)
                before=paths[0].read_bytes()
                def selected(*args):return run(*args,native=native)
                with patch.object(target,"run",selected):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert paths[0].read_bytes()==before and not list(root.glob("*.tmp"))
                results.append((paths[1].read_bytes(),paths[2].read_bytes()))
            assert results[0]==results[1],engine


def test_old_extension_uses_reference_before_any_work():
    real=target.metadata_json.library()
    for old in (None,object()):
        with patch.object(target.metadata_json,"library",return_value=old):
            with patch.object(target,"reference",return_value="reference") as reference:
                assert target.run(*([None]*9))=="reference"
                reference.assert_called_once()
    assert real is not None


def test_success_and_failure_do_not_retain_bridge_arguments():
    import sys
    class Job:
        index=0
        def capture(self,value):pass
        def complete_frame(self):pass
        def check(self,value):pass
    class Decoder:
        def decode(self,*args):raise AssertionError("nonframe decode")
    class Output:
        def writeframesraw(self,value):raise AssertionError("nonframe PCM")
    class Metadata:
        def write(self,value):pass
    def packet(*args):raise AssertionError("nonframe packet")
    raw=io.BytesIO();metadata=Metadata();output=Output();job=Job();decoder=Decoder();settings={}
    good=['{"type":"header"}\n'];bad=good+['[]\n']
    args=(good,raw,metadata,output,job,decoder,12345,settings,packet)
    target.run(*args)
    watched=args+(bad,)
    before=[sys.getrefcount(value) for value in watched]
    for _ in range(1000):
        target.run(*args)
        try:target.run(bad,*args[1:])
        except ValueError:pass
        else:raise AssertionError("bad root accepted")
    assert [sys.getrefcount(value) for value in watched]==before


if __name__=="__main__":
    test_native_trace_and_error_order_match_reference()
    test_real_default_and_koeori_loop_bytes_match()
    test_old_extension_uses_reference_before_any_work()
    test_success_and_failure_do_not_retain_bridge_arguments()
    print("native repair loop: traces/errors, no replay, default/Koeori bytes and old extension passed")
