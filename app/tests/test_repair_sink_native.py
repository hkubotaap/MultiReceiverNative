# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Direct native row transfer: ownership, exact bytes and sticky failures."""
import struct
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from core.audio import metadata_json,repair_output,repair_loop
from core.audio.repair_job import RepairJob
from test_repair_output_native import make_recording


def header():
    return struct.pack("<8sqqII16sB3x",b"T98RAW03",351200000,0,4,9,b"CSM",2)


def test_direct_rows_match_python_bridge_and_commit_counts():
    module=metadata_json.library()
    with tempfile.TemporaryDirectory() as folder:
        outputs=[]
        for direct in (False,True):
            root=Path(folder)/str(direct);root.mkdir();edu,wav=root/"stage.jsonl",root/"stage.wav"
            with repair_output.repair_outputs(edu,wav) as (metadata,output):
                job=RepairJob(output,header(),1280)
                sink=repair_output.sink_binding(module,metadata,output,job)
                assert sink is not None
                write=(lambda text:module.write_repair_sink(sink,text)) if direct else metadata.write
                write('{"type":"header","unknown":"\u58f0"}\n')
                for i in range(2):
                    pcm=bytearray(bytes([i+1,2])*640)
                    output.writeframesraw(pcm);pcm[:]=b"X"*1280
                    job.capture({"reason":"Key required" if i==0 else "Playing"})
                    job.complete_frame();write('{"type":"frame","F":1}\n')
                assert job.index==2 and job.waited
                job.check(b"")
            outputs.append((edu.read_bytes(),wav.read_bytes()))
        assert outputs[0]==outputs[1]


def test_capsule_retains_owner_but_rejects_destroyed_context():
    module=metadata_json.library()
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with repair_output.repair_outputs(root/"edu",root/"wav") as (metadata,output):
            job=RepairJob(output,header(),0);owner=output.output
            before=sys.getrefcount(owner)
            sink=repair_output.sink_binding(module,metadata,output,job)
            assert sys.getrefcount(owner)==before+1
            del sink;assert sys.getrefcount(owner)==before
            from types import SimpleNamespace
            with patch.object(output.output,"dll",SimpleNamespace(_handle=1)):
                assert repair_output.sink_binding(module,metadata,output,job) is None
            sink=repair_output.sink_binding(module,metadata,output,job)
            job.check(b"")
        try:module.write_repair_sink(sink,"{}\n")
        except ValueError as exc:assert str(exc)=="repair stage is closed or failed"
        else:raise AssertionError("destroyed context accepted")


def test_readonly_error_poisoning_matches_reference():
    module=metadata_json.library();results=[]
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);wav,edu=root/"wav",root/"edu"
        wav.write_bytes(b"original WAV");edu.write_bytes(b"original EDU")
        for direct in (False,True):
            with wav.open("rb") as w,edu.open("rb") as e:
                owner=repair_output.Output(repair_output.library(),w,e)
                output=repair_output.Wave(owner);metadata=repair_output.Metadata(owner)
                job=RepairJob(output,header(),640);sink=repair_output.sink_binding(module,metadata,output,job)
                try:
                    output.writeframesraw(b"AB"*640)
                    write=(lambda text:module.write_repair_sink(sink,text)) if direct else metadata.write
                    try:write("x"*70000+"\n")
                    except OSError as exc:results.append((type(exc),str(exc),exc.winerror))
                    else:raise AssertionError("readonly output accepted")
                    assert owner.failed and owner.pending==b"AB"*640 and job.index==0
                    try:write("{}\n")
                    except ValueError as exc:assert str(exc)=="repair stage is closed or failed"
                    else:raise AssertionError("failed context reused")
                finally:owner.destroy()
        assert results[0]==results[1]
        assert wav.read_bytes()==b"original WAV" and edu.read_bytes()==b"original EDU"


def test_encoding_precedes_closed_check_and_binding_respects_overrides():
    module=metadata_json.library()
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with repair_output.repair_outputs(root/"edu",root/"wav") as (metadata,output):
            job=RepairJob(output,header(),0)
            with patch.object(repair_output.Output,"row",lambda *args:None):
                assert repair_output.sink_binding(module,metadata,output,job) is None
            with patch.object(repair_output.Metadata,"write",lambda *args:None):
                assert repair_output.sink_binding(module,metadata,output,job) is None
            from types import SimpleNamespace
            with patch.object(output.output,"dll",SimpleNamespace(_handle=1)):
                assert repair_output.sink_binding(module,metadata,output,job) is None
            sink=repair_output.sink_binding(module,metadata,output,job)
            job.check(b"")
        errors=[]
        for write in (metadata.write,lambda text:module.write_repair_sink(sink,text)):
            try:write("\ud800")
            except UnicodeEncodeError as exc:errors.append(str(exc))
            else:raise AssertionError("surrogate accepted")
        assert errors[0]==errors[1]


def legacy_pcm_run(source,raw,metadata,output,job,decoder,key,settings,packet):
    module=metadata_json.library()
    return module.repair_loop_pcm(source,raw,metadata,output,job,decoder,key,settings,packet,metadata_json.loads,metadata_json.dumps,np.ndarray)


def test_real_default_and_koeori_sink_bytes_match_legacy_pcm_loop():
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
    test_direct_rows_match_python_bridge_and_commit_counts()
    test_capsule_retains_owner_but_rejects_destroyed_context()
    test_readonly_error_poisoning_matches_reference()
    test_encoding_precedes_closed_check_and_binding_respects_overrides()
    test_real_default_and_koeori_sink_bytes_match_legacy_pcm_loop()
    print("native row sink: exact bytes/counters, live owner, sticky IO errors, encoding and real repair passed")
