# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Compare RAW + ordinary EDU quality adapters; no decoding or audio output."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import key_tool
import post_decode
from core.audio import recording_io


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw",type=Path)
    parser.add_argument("edu",type=Path)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--repeats",type=int,default=15)
    args=parser.parse_args()
    if args.repeats<3:parser.error("Use at least 3 repeats")
    args.output_dir.mkdir(parents=True,exist_ok=False)
    library=recording_io.library;lookup=key_tool._edu_path
    if library() is None:raise RuntimeError("Build native recording I/O first")
    key_tool._edu_path=lambda _:str(args.edu)
    timing={k:dict(raw=[],quality=[]) for k in ("original","native")};reference=None
    try:
        for iteration in range(args.repeats+2):
            for enabled in ((False,True) if iteration%2 else (True,False)):
                recording_io.library=library if enabled else lambda:None
                start=time.perf_counter();raw=post_decode.read_raw(args.raw);elapsed=(time.perf_counter()-start)*1000
                start=time.perf_counter();quality=key_tool.edu_frame_quality(str(args.raw),len(raw[1]));quality_ms=(time.perf_counter()-start)*1000
                if reference is None:reference=raw,quality
                assert raw==reference[0] and quality==reference[1]
                if iteration>=2:
                    timing["native" if enabled else "original"]["raw"].append(elapsed)
                    timing["native" if enabled else "original"]["quality"].append(quality_ms)
    finally:
        recording_io.library=library;key_tool._edu_path=lookup
    report=dict(scope="RAW read/list adapter and ordinary EDU quality only; no decoding, UI or audio output",
        frames=len(reference[0][1]),exact_result=True,
        median_ms={k:{part:round(statistics.median(values),3) for part,values in parts.items()} for k,parts in timing.items()},samples_ms=timing,
        adapter=json.loads((Path(recording_io.__file__).with_name("native")/"recording_io.json").read_text(encoding="utf-8")))
    (args.output_dir/"result.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report["median_ms"]))


if __name__=="__main__":main()
