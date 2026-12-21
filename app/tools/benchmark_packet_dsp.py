# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Measure packet DSP components without receiver control or audio output."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.audio import listening_dsp
from core.audio.voice_playback import VoicePlayback
from core.audio.plc import PitchConcealer


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--repeats",type=int,default=15)
    args=parser.parse_args()
    if args.repeats<3:parser.error("Use at least 3 repeats")
    args.output_dir.mkdir(parents=True,exist_ok=False)
    library=listening_dsp.library
    if library() is None:raise RuntimeError("Build native packet DSP first")
    source=np.random.default_rng(12).integers(-9000,9000,80000,dtype=np.int16)
    cases={}
    def interpolate(high):
        decoder=VoicePlayback()
        return np.frombuffer(b''.join(decoder.upsample(source[i:i+640],6,high) for i in range(0,len(source),640)),'<i2')
    cases["linear_10s"]=lambda:interpolate(False)
    cases["fir_10s"]=lambda:interpolate(True)
    def pitch():
        decoder=PitchConcealer();decoder.push(source[:640]);return np.concatenate((decoder.conceal(1280),decoder.push(source[640:1280])))
    cases["pitch_gap_160ms"]=pitch
    def quality():
        decoder=VoicePlayback();pieces=[]
        for i in range(0,len(source),640):
            decoder.quality_target=0. if i//640%4==0 else .25 if i//640%4==1 else 1.
            pieces.append(decoder._apply_quality_gain(source[i:i+640]))
        return np.concatenate(pieces)
    cases["quality_ramps_10s"]=quality
    report=dict(scope="DSP only; no file read, packet dispatch, UI or audio output",cases={})
    try:
        for name,process in cases.items():
            samples={"original":[],"native":[]};reference=None
            for iteration in range(args.repeats+2):
                for enabled in ((False,True) if iteration%2 else (True,False)):
                    listening_dsp.library=library if enabled else lambda:None
                    started=time.perf_counter();output=process();elapsed=(time.perf_counter()-started)*1000
                    if reference is None:reference=output.copy()
                    np.testing.assert_array_equal(output,reference)
                    if iteration>=2:samples["native" if enabled else "original"].append(elapsed)
            report["cases"][name]=dict(exact_output=True,output_samples=len(reference),
                median_ms={k:round(statistics.median(v),3) for k,v in samples.items()},samples_ms=samples)
    finally:listening_dsp.library=library
    folder=Path(listening_dsp.__file__).with_name("native")
    report["adapter"]=json.loads((folder/"listening_dsp.json").read_text(encoding="utf-8"))
    (args.output_dir/"result.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({k:v["median_ms"] for k,v in report["cases"].items()}))


if __name__=="__main__":main()
