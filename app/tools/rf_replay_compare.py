# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Replay an IQ capture through the RF backend's C front end and channel bank, and digest what leaves.

    python tools/rf_replay_compare.py <capture.cf32> [seconds] [--native-correlator] [--json]

Builds the backend like main() from the capture's recorded arguments (<capture>.json) plus --replay, without a
flowgraph scheduler, and feeds the capture to the front end in 0.05 s pieces. The correlator's clock is the
sample count (so the per-second limits and the frame times do not depend on how fast this runs), the frames go
to a digest of their bytes and the status texts to another. --native-correlator swaps in the C correlator
(core/rf/native_correlator.py) on the same channel bank: both runs must print the same digests
(tests/test_rf_correlator.py). For what the C correlator covers so far: STD_T98_BACKFILL=0 and --without-search
(STD_T98_SYNC_LOOKBACK=0 also turns the re-extraction off).
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[1]

parser = argparse.ArgumentParser()
parser.add_argument("capture")
parser.add_argument("seconds", nargs="?", type=float, default=30.0)
parser.add_argument("--native-correlator", action="store_true")
parser.add_argument("--json", action="store_true")
parser.add_argument("--frames-out", help="save the exact length-prefixed frame packets for differential checks")
parser.add_argument("--construction-out", help="save filter coefficients for native-runtime comparisons")
parser.add_argument("--write-plan", metavar="PATH",
                    help="write the receiver's pipeline plan (the RF program's input) and stop")
parser.add_argument("--without-search", action="store_true",
                    help="no call-head search in the Python correlator (the C one has none yet)")
options = parser.parse_args()
capture = options.capture
os.chdir(APP)
sys.path.insert(0, str(APP))
meta = json.loads(Path(capture + ".json").read_text(encoding="utf-8"))
args = list(meta["args"])
if "--control-socket" in args:
    i = args.index("--control-socket")
    del args[i:i + 2]
sys.argv = ["backend"] + args + ["--replay", capture]

import numpy as np  # noqa: E402

import std_t98_30ch_multi_rf_backend as backend  # noqa: E402
from core.rf.backend_config import load_config  # noqa: E402
from ipc.message_schema import FramePacket  # noqa: E402

KINDS = (("flywheel", 1 << 4), ("lookback", 1 << 5), ("inverted", 1 << 7), ("dual", 1 << 8), ("backfill", 1 << 9))


class Frames:
    def __init__(self):
        self.count, self.digest, self.kinds = 0, hashlib.sha256(), {}
        self.output = open(options.frames_out, 'wb') if options.frames_out else None

    def send(self, payload):
        packet = FramePacket.decode(payload)
        self.count += 1
        self.digest.update(len(payload).to_bytes(4, "little") + payload)
        if self.output:self.output.write(len(payload).to_bytes(4, 'little') + payload)
        for name, bit in KINDS:
            if packet.flags & bit:
                self.kinds[name] = self.kinds.get(name, 0) + 1
        return True

    def close(self):
        pass


class Statuses:
    def __init__(self):
        self.count, self.digest = 0, hashlib.sha256()

    def publish(self, channel_id=0, payload_dict=None):
        self.count += 1
        self.digest.update(json.dumps([channel_id, payload_dict], ensure_ascii=True, separators=(",", ":")).encode())
        return True

    def close(self):
        pass


parsed = backend._parse_args()
config = load_config(parsed)
backend_options = {"c_chanbank": True, "c_frontend": True}
if parsed.weak_demod:
    backend_options["weak_demod"] = True
if parsed.dual_demod:
    backend_options["dual_demod"] = True
if parsed.ralcwi_frequencies:
    backend_options["ralcwi_frequencies"] = tuple(float(v) for v in parsed.ralcwi_frequencies.split(","))
frames, statuses = Frames(), Statuses()
tb = backend.test3(config=config, replay=capture, correct_iq=not parsed.no_correct_iq, frame_transport=frames,
                   **backend_options)
rate = float(meta["sample_rate"])
if options.construction_out:
    dsp=tb.channel_bank.dsp
    primary=getattr(dsp,'primary',dsp)
    construction={'frontend':tb.frontend_block.frontend.plan,'bank':primary.plan}
    alternate=getattr(dsp,'alternate',None)
    if alternate is not None:construction['alternate']=alternate.plan
    if hasattr(tb.channel_bank,'dsps'):construction['weak_bank']=tb.channel_bank.dsps[1].plan
    Path(options.construction_out).write_text(json.dumps(construction),encoding='utf-8')
fed = [0]
if options.write_plan:
    Path(options.write_plan).write_text(json.dumps(tb.pipeline_plan()), encoding="utf-8")
    print(f"plan written to {options.write_plan}")
    sys.stdout.flush()
    os._exit(0)


class SampleClock:
    @staticmethod
    def monotonic():
        return 1000.0 + fed[0] / rate

    @staticmethod
    def monotonic_ns():
        return 1_000_000_000_000 + int(fed[0] * 1e9 / rate)


reference = tb.sync_word_corr
if hasattr(tb,'weak_sync_word_corr'):
    tb.weak_sync_word_corr.clock=SampleClock
    tb.weak_sync_word_corr.next_debug_report_at=SampleClock.monotonic()+1.0
shadow = getattr(tb.channel_bank, "correlator", None)
shadow = shadow if type(shadow).__name__ == "CorrelatorShadow" else None
if shadow is None:     # (the live shadow check, STD_T98_RF_SHADOW=1, keeps its own clock per batch)
    reference.clock = SampleClock
    reference.next_debug_report_at = SampleClock.monotonic() + 1.0
    reference.status_publisher = statuses
    live = getattr(tb.channel_bank, "correlator", None)
    if type(live).__name__ == "NativeCorrelator":   # STD_T98_RF_NATIVE_CORRELATOR=1: the receiver's own swap
        live.status_publisher = statuses
        live.set_clock(SampleClock)
if options.without_search:
    reference.lookback_source = None
if options.native_correlator:
    from core.rf.native_correlator import NativeCorrelator
    tb.channel_bank.correlator = NativeCorrelator(reference, tb.channel_bank.dsp)
block = tb.frontend_block
data = np.fromfile(capture, dtype=np.complex64, count=int(rate * options.seconds))
piece = int(rate * 0.05)
cpu, wall = time.process_time(), time.perf_counter()
for start in range(0, len(data), piece):
    fed[0] = start
    block.feed(0, data[start:start + piece])
cpu, wall = time.process_time() - cpu, time.perf_counter() - wall
if hasattr(tb.channel_bank,'selector'):tb.channel_bank.selector.flush(final=True)
if frames.output:frames.output.close()
result = {"seconds": round(len(data) / rate, 3), "frames": frames.count, "frames_digest": frames.digest.hexdigest(),
          "statuses": statuses.count, "statuses_digest": statuses.digest.hexdigest(), "kinds": frames.kinds,
          "cpu_s": round(cpu, 3), "wall_s": round(wall, 3)}
if shadow is not None:
    result["shadow"] = shadow.counts
result["detections"] = sum(reference.sync_detect_count)
result["last_detect_at"] = round(max(reference.last_detect_at), 3)
print(json.dumps(result) if options.json else
      f"{result['seconds']} s: {frames.count} frames {result['frames_digest'][:16]}, {statuses.count} status texts "
      f"{result['statuses_digest'][:16]}, {frames.kinds}; CPU {cpu:.2f} s, wall {wall:.2f} s")
sys.stdout.flush()
os._exit(0)
