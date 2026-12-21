# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native metadata-only RIFF traversal compared with CPython wave."""
import io
import json
import random
import struct
import tempfile
from pathlib import Path
from unittest.mock import patch
import wave
from core.audio import repair_sources as target
from test_repair_output_native import make_recording


def chunk(name,body):
    return name+struct.pack("<I",len(body))+body+(b"\0" if len(body)%2 else b"")


def riff(chunks):
    body=b"WAVE"+b"".join(chunks)
    return b"RIFF"+struct.pack("<I",len(body))+body


def fmt(tag=1,bits=16,channels=1,rate=8000,extra=b""):
    body=struct.pack("<HHIIHH",tag,channels,rate,1234,7,bits)
    if tag==0xfffe:
        body+=struct.pack("<HHI",22,bits,0)+bytes.fromhex("0100000000001000800000aa00389b71")
    return chunk(b"fmt ",body+extra)


def reference(data):
    try:
        with wave.open(io.BytesIO(data),"rb") as source:
            if (source.getnchannels(),source.getsampwidth(),source.getframerate())!=(1,2,8000):return None
            return source.getnframes()
    except (wave.Error,EOFError,RuntimeError):return None


def test_native_chunks_and_mutations_match_wave():
    rng=random.Random(3601)
    corpus=[]
    for i in range(1200):
        parts=[chunk(b"JUNK",rng.randbytes(rng.randrange(20))) for _ in range(rng.randrange(4))]
        parts.append(fmt(tag=rng.choice([1,0xfffe,3]),bits=rng.choice([0,8,9,15,16,17,24]),channels=rng.choice([0,1,2]),rate=rng.choice([8000,16000]),extra=rng.randbytes(rng.randrange(6))))
        parts+=[chunk(b"LIST",rng.randbytes(rng.randrange(20))) for _ in range(rng.randrange(3))]
        parts.append(chunk(b"data",rng.randbytes(rng.randrange(50))))
        data=riff(parts);corpus.append(data)
        corpus.append(data[:rng.randrange(len(data)+1)])
    for tag in (1,0xfffe):
        data=riff([chunk(b"JUNK",b"odd"),fmt(tag=tag),chunk(b"LIST",b"abcd"),chunk(b"data",b"ab"*20)])
        corpus.extend([data,data[:-20],data[:4]+struct.pack("<I",12)+data[8:]])
    corpus += [riff([chunk(b"data",b"ab"),fmt()]),riff([fmt(),fmt(channels=2),chunk(b"data",b"ab")])]
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/"metadata.wav"
        for i,data in enumerate(corpus):
            path.write_bytes(data)
            assert target.wave_frames(path)==reference(data),(i,data.hex())


def test_alternate_layout_real_repair_without_wave_reader():
    from core.audio.recording_repair import repair_key_waiting_wav
    import core.audio.repair_execution as repair
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        for engine in ("auto","koeori-c"):
            results=[]
            for tag in (1,0xfffe):
                directory=root/(engine+str(tag));directory.mkdir();paths=make_recording(directory)
                pcm=paths[2].read_bytes()[44:]
                paths[2].write_bytes(riff([chunk(b"JUNK",b"odd"),fmt(tag=tag),chunk(b"LIST",b"test"),chunk(b"data",pcm)]))
                raw_before=paths[0].read_bytes()
                with patch.object(repair.wave,"open",side_effect=AssertionError("Python wave fallback on supported input")):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert paths[0].read_bytes()==raw_before and not list(directory.glob("*.tmp"))
                results.append((paths[1].read_bytes(),paths[2].read_bytes()))
            assert results[0]==results[1],engine


if __name__=="__main__":
    test_native_chunks_and_mutations_match_wave()
    test_alternate_layout_real_repair_without_wave_reader()
    print("RIFF chunk traversal, truncation/format parity and default/Koeori repair without wave fallback: passed")
