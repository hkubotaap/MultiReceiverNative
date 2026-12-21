# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare eager/list PCM playback with packed/array playback, without output."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from post_decode import (read_raw,read_raw_for_playback,IndependentCodec,
                         decode_to_pcm,decode_to_pcm_array)
from core.crypto.secret_key import parse_secret_key
from core.audio.recording_io import PackedFrames


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw",type=Path)
    parser.add_argument("--key",default="0")
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--repeats",type=int,default=11)
    args=parser.parse_args()
    if args.repeats<3:parser.error("Use at least 3 repeats")
    args.output_dir.mkdir(parents=True,exist_ok=False);key=parse_secret_key(args.key)
    reference=None;times={name:{part:[] for part in ("load","first","total")} for name in ("eager","packed")}
    for iteration in range(args.repeats+2):
        for compact in ((False,True) if iteration%2 else (True,False)):
            start=time.perf_counter()
            recording=(read_raw_for_playback if compact else read_raw)(args.raw)
            frames=recording[1];loaded=(time.perf_counter()-start)*1000
            if compact and not isinstance(frames,PackedFrames):raise RuntimeError("Native packed reader unavailable")
            codec=IndependentCodec()
            def decode(part):
                return decode_to_pcm_array(part,key,codec) if compact else np.array(decode_to_pcm(part,key,codec),np.int16)
            chunks=[decode(frames[:2])];first=(time.perf_counter()-start)*1000
            chunks += [decode(frames[i:i+32]) for i in range(2,len(frames),32)]
            pcm=np.concatenate(chunks);total=(time.perf_counter()-start)*1000
            if reference is None:reference=pcm
            np.testing.assert_array_equal(pcm,reference)
            if not codec.native_batches:raise RuntimeError("Native batch codec unavailable")
            if iteration>=2:
                for part,value in (("load",loaded),("first",first),("total",total)):
                    times["packed" if compact else "eager"][part].append(value)
    report=dict(scope="RAW load + codec setup + progressive decode + PCM assembly; excludes CRC, gain, UI and output device",
        frames=len(frames),samples=len(reference),exact_pcm=True,pcm_sha256=hashlib.sha256(reference.tobytes()).hexdigest(),
        median_ms={name:{part:round(statistics.median(values),3) for part,values in parts.items()} for name,parts in times.items()},samples_ms=times)
    folder=Path(__file__).resolve().parents[1]/"core/audio/native"
    report["adapters"]={name:json.loads((folder/(name+".json")).read_text(encoding="utf-8"))
                        for name in ("recording_io","library_decode")}
    report["codec_sha256"]=hashlib.sha256(Path(codec.engine.decoder._lib._name).read_bytes()).hexdigest()
    (args.output_dir/"result.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report["median_ms"]))


if __name__=="__main__":main()
