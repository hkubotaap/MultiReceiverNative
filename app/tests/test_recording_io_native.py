# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native file parsing preserves ordinary recording playback conventions."""
import json
import struct

import numpy as np
import pytest

import key_tool
import post_decode
from core.audio import recording_io
from core.protocol.voice_codec import UnsupportedVoiceCodecError


@pytest.fixture
def backend():
    function=recording_io.library
    if function() is None:
        pytest.skip("Build native recording I/O first")
    return function


@pytest.mark.parametrize("version", [1,2,3])
@pytest.mark.parametrize("blocks", [1,4,7])
@pytest.mark.parametrize("secret", [0,1,2,9])
def test_raw_versions_layouts_flags_and_incomplete_burst(tmp_path,monkeypatch,backend,version,blocks,secret):
    folder=tmp_path/"録音";folder.mkdir();path=folder/"試聴.t98raw"
    header=bytearray({1:32,2:48,3:52}[version]);header[:8]=f"T98RAW0{version}".encode()
    struct.pack_into("<q",header,8,-351212500);struct.pack_into("<II",header,24,blocks,9)
    if version>=2:header[32:48]=b"  user\xff\x00padding!"
    if version==3:header[48]=secret
    # 3 complete bursts, followed by an incomplete block/burst.
    body=np.random.default_rng(3).integers(0,256,blocks*9*3+5,dtype=np.uint8).tobytes()
    path.write_bytes(header+body)
    got=post_decode.read_raw(path)
    monkeypatch.setattr(recording_io,"library",lambda:None)
    assert got==post_decode.read_raw(path)


@pytest.mark.parametrize("kind", ["empty", "bad_magic", "short", "zero_blocks", "bad_size", "ralcwi", "unknown_codec", "missing"])
def test_raw_empty_and_error_types_match_reference(tmp_path,monkeypatch,backend,kind):
    path=tmp_path/"source.t98raw";header=bytearray(52);header[:8]=b"T98RAW03"
    struct.pack_into("<II",header,24,4,9)
    if kind=="bad_magic":header[:8]=b"BADRAW03"
    elif kind=="short":header=header[:40]
    elif kind=="zero_blocks":struct.pack_into("<I",header,24,0)
    elif kind=="bad_size":struct.pack_into("<I",header,28,8)
    elif kind=="ralcwi":header[49]=1
    elif kind=="unknown_codec":header[49]=7
    if kind!="missing":path.write_bytes(header)
    if kind=="empty":
        assert post_decode.read_raw(path)[1]==[]
        return
    error=FileNotFoundError if kind=="missing" else UnsupportedVoiceCodecError if kind in ("ralcwi","unknown_codec") else ValueError
    with pytest.raises(error):post_decode.read_raw(path)
    monkeypatch.setattr(recording_io,"library",lambda:None)
    with pytest.raises(error):post_decode.read_raw(path)


@pytest.mark.parametrize("kind", ["normal","partial","extra","none","bad_json","nonobject","wrong_schema","invalid_utf8","bom","nonfinite","truthy"])
def test_ordinary_quality_matches_reference(tmp_path,monkeypatch,backend,kind):
    path=tmp_path/"quality.jsonl"
    rows=[dict(type="frame",F=1,rich=dict(parityOK=True,M=i%4),sacch=dict(crcOK=i%2==0)) for i in range(7)]
    count=7
    if kind=="partial":rows=rows[:3]
    elif kind=="extra":rows.append(rows[0])
    elif kind=="none":rows=[]
    elif kind=="nonobject":rows.insert(2,[])
    elif kind=="wrong_schema":rows[2]["rich"]="invalid"
    elif kind=="nonfinite":
        rows[0]["measurement"]=float("nan");rows[1]["sacch"]["crcOK"]=float("inf")
    elif kind=="truthy":
        rows[0]["F"]=True;rows[0]["rich"]["M"]=True;rows[1]["sacch"]["crcOK"]="";rows[2]["rich"]=[]
    text="\n".join(json.dumps(row) for row in rows)
    if kind=="bad_json":text="broken json\n"+text
    if kind=="bom":text="\ufeff"+text
    path.write_bytes(text.encode()+ (b"\n\xff" if kind=="invalid_utf8" else b""))
    monkeypatch.setattr(key_tool,"_edu_path",lambda *args:str(path))
    got=key_tool.edu_frame_quality("chosen.t98raw",count)
    monkeypatch.setattr(recording_io,"library",lambda:None)
    assert got==key_tool.edu_frame_quality("chosen.t98raw",count)


def test_quality_differential_valid_unusual_values_and_invalid_lines(tmp_path,monkeypatch,backend):
    import random
    randomizer=random.Random(91)
    path=tmp_path/"quality.jsonl"
    monkeypatch.setattr(key_tool,"_edu_path",lambda *args:str(path))
    values=[None,False,True,0,1,2,3,1.,float("nan"),float("inf"),"",[],{},[0],{"a":0},"日本語", "\ud800"]
    for case in range(300):
        rows=[]
        for i in range(randomizer.randrange(1,9)):
            row=dict(type=randomizer.choice(["frame","header",None]),F=randomizer.choice([1,1,True,0]))
            row["rich"]=(dict(parityOK=randomizer.choice(values),M=randomizer.choice(values))
                         if randomizer.random()<.8 else randomizer.choice(values))
            row["sacch"]=(dict(crcOK=randomizer.choice(values))
                          if randomizer.random()<.8 else randomizer.choice(values))
            row["ignored"]={"rich":{"F":1,"M":[1,2,3]},"unicode":"\udfff","array":[None,{},False]}
            rows.append(json.dumps(row))
        if case%5==0:rows.insert(0,'{"F":1, "ignored":[1,]}')
        if case%7==0:rows.insert(0,'{"F":1,"rich":{"M":0},"rich":{"M":3,"parityOK":true}}')
        if case%11==0:rows.insert(0,'{"\\u0046":1,"rich":{"parityOK":[],"M":1e0}}')
        separator=randomizer.choice(["\n","\r\n","\r"])
        path.write_bytes(separator.join(rows).encode())
        monkeypatch.setattr(recording_io,"library",backend)
        got=key_tool.edu_frame_quality("chosen.t98raw",7)
        monkeypatch.setattr(recording_io,"library",lambda:None)
        assert got==key_tool.edu_frame_quality("chosen.t98raw",7),case


def test_raw_handle_is_snapshot_and_short_copy_does_not_write(tmp_path,backend):
    import ctypes as ct
    path=tmp_path/"snapshot.t98raw";header=bytearray(52);header[:8]=b"T98RAW03"
    struct.pack_into("<II",header,24,4,9);payload=bytes(range(36));path.write_bytes(header+payload)
    dll=backend();info,status,error=recording_io.RawInfo(),ct.c_int(),ct.c_int()
    handle=dll.recording_io_open(str(path),ct.byref(info),ct.byref(status),ct.byref(error))
    assert handle and status.value==0
    try:
        path.write_bytes(header+bytes(36))
        output=(ct.c_uint8*36)(*([77]*36))
        assert dll.recording_io_copy(handle,output,35)==-1 and bytes(output)==bytes([77]*36)
        assert dll.recording_io_copy(handle,output,36)==0 and bytes(output)==payload
    finally:
        dll.recording_io_close(handle)


@pytest.mark.parametrize('escape',[r'\u00GG',r'\u000x',r'\u00Z1',r'\u00/F'])
def test_invalid_unicode_escape_is_not_a_valid_quality_row(tmp_path,monkeypatch,backend,escape):
    path=tmp_path/'quality.jsonl'
    path.write_text('{"F":1,"ignored":"'+escape+'","rich":{"parityOK":true,"M":3}}',encoding='utf-8')
    monkeypatch.setattr(key_tool,'_edu_path',lambda *args:str(path))
    native=key_tool.edu_frame_quality('dummy.t98raw',1)
    monkeypatch.setattr(recording_io,'library',lambda:None)
    assert native==key_tool.edu_frame_quality('dummy.t98raw',1)==None
    path.write_text('{"F":1,"ignored":"'+escape+'","rich":{"parityOK":true,"M":3}}\n'
        +json.dumps({'type':'frame','F':1,'rich':{'parityOK':True,'M':3},'sacch':{'crcOK':True}}),encoding='utf-8')
    monkeypatch.setattr(recording_io,'library',backend)
    native=key_tool.edu_frame_quality('dummy.t98raw',1)
    monkeypatch.setattr(recording_io,'library',lambda:None)
    assert native is not None and native==key_tool.edu_frame_quality('dummy.t98raw',1)
