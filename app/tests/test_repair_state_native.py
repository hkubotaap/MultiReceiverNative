# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Canonical native job state bridges and guarded compatibility paths."""
import io
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from core.audio import metadata_json,repair_output,repair_loop
from core.audio.repair_job import RepairJob
from test_repair_sink_native import header,legacy_pcm_run
from test_repair_output_native import make_recording


def test_state_bridge_matches_wait_counts_queue_freeze_and_saved_index():
    module=metadata_json.library()
    reasons=[{}, {"reason":"Key required"},{"reason":"Call state pending"},{"reason":"Playing"},{"reason":None},{"reason":["Key required"]}]
    with tempfile.TemporaryDirectory() as folder:
        outputs=[]
        for direct in (False,True):
            root=Path(folder)/str(direct);root.mkdir();edu,wav=root/"edu",root/"wav"
            with repair_output.repair_outputs(edu,wav) as (metadata,output):
                job=RepairJob(output,header(),len(reasons)*640)
                sink=repair_output.sink_binding(module,metadata,output,job);assert sink is not None
                for i,previous in enumerate(reasons):
                    assert module.repair_sink_index(sink)==job.index==i
                    if direct:assert module.capture_repair_sink(sink,previous) is None
                    else:job.capture(previous)
                    pcm=bytearray(bytes([i,2])*640)
                    if direct:module.queue_repair_sink(sink,pcm)
                    else:output.writeframesraw(pcm)
                    pcm[:]=b"X"*1280
                    if not direct:job.complete_frame()
                    text=json.dumps(previous)+"\n"
                    if direct:module.write_repair_sink(sink,text)
                    else:metadata.write(text)
                assert tuple(output.output.job_status)==(len(reasons),2,len(reasons)*640)
                job.check(b"")
            assert module.repair_sink_index(sink)==job.index==len(reasons)
            try:module.queue_repair_sink(sink,b"AB"*640)
            except ValueError as exc:assert str(exc)=="repair stage is closed or failed"
            else:raise AssertionError("closed queue accepted")
            outputs.append((edu.read_bytes(),wav.read_bytes()))
        assert outputs[0]==outputs[1]


def test_bound_loop_uses_c_state_without_python_state_calls():
    module=metadata_json.library()
    class Decoder:
        recording_actions=["VOICE"]*4
        last_reason="Playing"
        def decode(self,*args):return np.zeros(640,dtype=np.int16),None
    def unexpected(*args):raise AssertionError("Python frame state path")
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with repair_output.repair_outputs(root/"edu",root/"wav") as (metadata,output):
            job=RepairJob(output,header(),1280);sink=repair_output.sink_binding(module,metadata,output,job)
            rows=[json.dumps({"type":"frame","F":1,"playback":{"reason":"Key required"}})]*2
            with patch.object(RepairJob,"capture",unexpected),patch.object(RepairJob,"complete_frame",unexpected), \
                 patch.object(RepairJob,"index",property(unexpected)),patch.object(repair_output.Wave,"writeframesraw",unexpected):
                module.repair_loop_sink(rows,io.BytesIO(b"x"*72),metadata,output,job,Decoder(),12345,{},
                    lambda index,*args:index,metadata_json.loads,metadata_json.dumps,np.ndarray,sink)
            assert job.index==2 and job.waited and output.output.pending is None


def test_mapping_subclass_and_patched_state_decline_fast_binding():
    module=metadata_json.library()
    class Previous(dict):
        def get(self,*args):return "Key required"
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with repair_output.repair_outputs(root/"edu",root/"wav") as (metadata,output):
            job=RepairJob(output,header(),0);sink=repair_output.sink_binding(module,metadata,output,job)
            previous=Previous()
            assert module.capture_repair_sink(sink,previous) is NotImplemented
            job.capture(previous);assert output.output.job_waited
            output.output.job_waited=False
            for cls,name,value in [(RepairJob,"capture",lambda *a:None),(RepairJob,"complete_frame",lambda *a:None),
                (RepairJob,"index",property(lambda self:99)),(repair_output.Output,"queue_pcm",lambda *a:None),
                (repair_output.Wave,"writeframesraw",lambda *a:None)]:
                with patch.object(cls,name,value):assert repair_output.sink_binding(module,metadata,output,job) is None
            owner=output.output;before=(sys.getrefcount(owner),sys.getrefcount(owner.dll))
            for _ in range(10000):module.bind_repair_sink(owner)
            assert (sys.getrefcount(owner),sys.getrefcount(owner.dll))==before
            job.check(b"")


def test_real_default_and_koeori_state_bytes_match_reference_adapters():
    from core.audio.recording_repair import repair_key_waiting_wav
    native=repair_loop.run
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            result=[]
            for direct in (False,True):
                root=Path(folder)/(engine+str(direct));root.mkdir();paths=make_recording(root)
                with patch.object(repair_loop,"run",native if direct else legacy_pcm_run):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert not list(root.glob("*.tmp"))
                result.append(tuple(p.read_bytes() for p in paths))
            assert result[0]==result[1]


if __name__=="__main__":
    test_state_bridge_matches_wait_counts_queue_freeze_and_saved_index()
    test_bound_loop_uses_c_state_without_python_state_calls()
    test_mapping_subclass_and_patched_state_decline_fast_binding()
    test_real_default_and_koeori_state_bytes_match_reference_adapters()
    print("native frame state: wait/count/queue parity, closed snapshots, guarded adapters and exact repair passed")
