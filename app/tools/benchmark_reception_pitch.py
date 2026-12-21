# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Check reception/pitch equivalence and time both native and reference paths."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.audio import listening_dsp
from core.audio.plc import estimate_pitch
from core.audio.reception_quality import ReceptionQuality


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--repeats",type=int,default=15)
    args=parser.parse_args()
    if args.repeats<3:parser.error("Use at least 3 repeats")
    args.output_dir.mkdir(parents=True,exist_ok=False)
    if listening_dsp.library() is None or listening_dsp._numpy_dot() is None:
        raise RuntimeError("Native reception/pitch or supported BLAS unavailable")
    rng=np.random.default_rng(71)
    histories=[rng.normal(0,3000,580) for _ in range(300)]
    for period in (20,23,40,57,80,100,140):
        t=np.arange(580);histories.append(8000*np.sin(2*np.pi*t/period)+3200*np.sin(4*np.pi*t/period))
    histories += [np.zeros(580),np.ones(580)*3000]
    for history in histories:
        assert listening_dsp.estimate_pitch(history,160,20,140)==estimate_pitch(history,native=False)
    a,b=ReceptionQuality(),ReceptionQuality(native=False)
    assert a._native is not None
    for i in range(2000):
        quality=dict(missed=[0,1,None,-1,True,30][i%6],mode=[0,1,2,3,4,5,True,None][i%8],parity_ok=bool(i%5))
        bad=[None if int(x)==2 else bool(x) for x in rng.integers(0,3,4)]
        a.observe(quality,bad);b.observe(quality,bad)
        assert a._native is not None
        assert a.counts==b.counts and a.max_gap_ms==b.max_gap_ms and a.percent==b.percent and a.short_percent==b.short_percent
        assert a._native.values()==list(b.window)
    packet_rows=[(dict(missed=int(i%17==0),mode=3,parity_ok=True),[bool(i%9==0),False,False,False]) for i in range(1000)]
    timings={mode:{"reference":[],"native":[]} for mode in ("pitch_100","reception_1000")}
    for mode in timings:
        reference=None
        for iteration in range(args.repeats+2):
            for native in ((False,True) if iteration%2 else (True,False)):
                start=time.perf_counter()
                if mode=="pitch_100":
                    result=[estimate_pitch(h,native=native) for h in histories[:100]]
                else:
                    q=ReceptionQuality(native=native)
                    for i,(quality,bad) in enumerate(packet_rows):
                        q.observe(quality,bad);rate=q.short_percent
                        if i%5==0:rate=q.percent
                    result=q.counts.copy(),q.max_gap_ms,q.percent,q.short_percent
                elapsed=(time.perf_counter()-start)*1000
                if reference is None:reference=result
                else:assert result==reference
                if iteration>=2:timings[mode]["native" if native else "reference"].append(elapsed)
    module,pointer,bits=listening_dsp._numpy_dot()
    report=dict(scope="pitch search / reception observe + window percentages; excludes packet decode, UI and device",
        verified_pitch_histories=len(histories),verified_reception_packets=2000,exact_decisions=True,numpy_version=np.__version__,
        blas=dict(file=Path(module._name).name,integer_bits=bits,sha256=hashlib.sha256(Path(module._name).read_bytes()).hexdigest()),
        median_ms={k:{name:round(statistics.median(values),3) for name,values in v.items()} for k,v in timings.items()},samples_ms=timings,
        adapter=json.loads((Path(listening_dsp.__file__).with_name("native")/"listening_dsp.json").read_text(encoding="utf-8")))
    (args.output_dir/"result.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(dict(report["median_ms"],blas_integer_bits=bits)))


if __name__=="__main__":main()
