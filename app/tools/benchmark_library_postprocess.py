# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare fixed-volume and CRC processing without decoding or audio output."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import key_tool
from core.audio import library_postprocess as native


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--seconds",type=int,default=30)
    parser.add_argument("--repeats",type=int,default=15)
    args=parser.parse_args()
    if args.seconds<1 or args.repeats<3:
        parser.error("Use positive seconds and at least 3 repeats")
    args.output_dir.mkdir(parents=True,exist_ok=False)
    library=native.library
    if library() is None:
        raise RuntimeError("Build native recording postprocess first")
    report=dict(scope="fixed-volume/CRC processing only; no decoding, UI or audio output",cases={})
    rng=np.random.default_rng(45)
    cases={}
    for rate in (8000,48000):
        t=np.arange(rate*args.seconds+37)/rate
        pcm=(rng.normal(0,80,len(t))+(200+6000*(.5+.5*np.sin(2*np.pi*.5*t)))*np.sin(2*np.pi*231*t)).astype(np.int16)
        cases[f"{rate}_whole"]=(pcm,rate,"whole")
        cases[f"{rate}_stream"]=(pcm,rate,"stream")
        if rate==8000:
            for mode in ("raw","mute","skip","repeat"):
                cases[f"crc_{mode}"]=(pcm[:len(pcm)//640*640],rate,mode)
    try:
        for name,(pcm,rate,mode) in cases.items():
            rows=[None if i%13==0 else (i%9 in (0,1,7),[True,i%7!=0,i%5!=0,True]) for i in range(len(pcm)//640)]
            timing=dict(original=[],native=[]);reference=None
            for iteration in range(args.repeats+2):
                for enabled in ((False,True) if iteration%2 else (True,False)):
                    native.library=library if enabled else lambda:None
                    start=time.perf_counter()
                    if mode=="whole":
                        output=key_tool.normalize_speech(pcm);info=None
                    elif mode=="stream":
                        controller=key_tool._ListeningVolume(rate,True,False,1.)
                        first=rate*16//100;step=rate*256//100
                        pieces=[controller.process(pcm[:first])]
                        pieces += [controller.process(pcm[i:i+step]) for i in range(first,len(pcm),step)]
                        output=np.concatenate(pieces);info=controller.gain
                    else:
                        output,info=key_tool.conceal_pcm(pcm,rows,mode)
                    elapsed=(time.perf_counter()-start)*1000
                    if reference is None:
                        reference=(output.copy(),info)
                    np.testing.assert_array_equal(output,reference[0]);assert info==reference[1]
                    if iteration>=2:
                        timing["native" if enabled else "original"].append(elapsed)
            report["cases"][name]=dict(input_samples=len(pcm),output_samples=len(reference[0]),exact_pcm=True,
                median_ms={k:round(statistics.median(v),3) for k,v in timing.items()},samples_ms=timing)
    finally:
        native.library=library
    manifest=Path(native.__file__).with_name("native")/"library_postprocess.json"
    report["adapter"]=json.loads(manifest.read_text(encoding="utf-8"))
    (args.output_dir/"result.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({k:v["median_ms"] for k,v in report["cases"].items()}))


if __name__=="__main__":
    main()
