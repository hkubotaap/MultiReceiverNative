# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Runs the receiver without GNU Radio (STD_T98_NO_GR=1) on a simulated radio and prints a JSON report.

  python native_harness.py <scenario>

Used by tests/test_native_receiver.py in a fresh process, because the choice between GNU Radio and the native
runtime is made when the modules are imported. Scenarios:
  frames   a station on channel 60 through the ring, the C front end and the LO rotator
  switch   ... then a live band switch and a station on another band's channel 20
  capture  the IQ recording opened and closed live
  fail     the radio fails mid-run: the graph must end by itself, with the reason
  replay   a recording replayed through the native file source and throttle
  dqpsk    a DQPSK scan branch assigned and released on the native filters
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from dataclasses import replace

os.environ["STD_T98_NO_GR"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import numpy as np  # noqa: E402

import ipc.transport._tcp as tcp_transport  # noqa: E402
import ipc.transport.uds_seqpacket as uds_transport  # noqa: E402

for name in ("FRAME", "STATUS"):    # private ports: the defaults may belong to a live stack
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        endpoint = f"127.0.0.1:{probe.getsockname()[1]}"
    for module in (tcp_transport, uds_transport):
        setattr(module, f"DEFAULT_MULTI_{name}_SOCKET_PATH", endpoint)

from core.rf import sdr_device, sdr_overflow  # noqa: E402
from core.rf.backend_config import BackendConfig, apply_band  # noqa: E402
from core.rf.channel_plan import BANDS_BY_KEY  # noqa: E402
from ipc.message_schema import FRAME_FLAG_SYNC_DETECTED, FramePacket  # noqa: E402
import std_t98_30ch_multi_rf_backend as backend  # noqa: E402

SYNC = [-3, 1, -3, 3, -3, -3, 3, 3, -1, 3]
CHANNEL_ID = 60
report = {}


def station_iq(config, seconds, lo_offset=0.0, index=CHANNEL_ID - 1, channels=None, rate=None):
    rate = rate or config.sdr.sample_rate
    spacing = config.channelizer.channel_spacing
    offset = (index - (channels or config.channelizer.num_channels) // 2) * spacing - lo_offset
    rng = np.random.default_rng(5)
    frames = int(seconds * 2400 / 192) + 1
    symbols = np.concatenate([np.concatenate((SYNC, rng.choice([-3, -1, 1, 3], 192 - len(SYNC))))
                              for _ in range(frames)]).astype(float)
    up = 64
    fine = np.repeat(symbols, up)
    kernel = np.hanning(up)
    fine = np.convolve(fine, kernel / kernel.sum(), mode="same") * 315.0 + offset
    phase = 2 * np.pi * np.cumsum(fine) / (2400 * up)
    t = np.arange(int(seconds * rate)) / rate
    iq = 0.3 * np.exp(1j * np.interp(t, np.arange(len(phase)) / (2400 * up), phase))
    iq += 0.003 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    return iq.astype(np.complex64)


def feed(device, iq, stop, chunk=16384):
    interval = chunk / device.sample_rate
    started = time.monotonic()
    for number, at in enumerate(range(0, len(iq), chunk)):
        delay = started + number * interval - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        if stop.is_set():
            return
        device.push(np.ascontiguousarray(iq[at:at + chunk]).view(np.float32), "f32")


def receiver(lo_offset=350_000.0, replay=None):
    real = sdr_device.Device
    opened = []
    sdr_device.Device = lambda driver, serial="", index=0, bl=0, bn=0: opened.append(real("test", "silent")) or opened[-1]
    config = apply_band(BackendConfig(), "351")
    config = replace(config, sdr=replace(config.sdr, sample_rate=2_000_000.0, freq_err_offset=0.0, agc=False,
                                         lo_offset=lo_offset))
    tb = backend.test3(config=config, replay=replay, c_chanbank=True, c_frontend=True)
    frames = []
    tb.sync_word_corr.transport.send = lambda payload: frames.append(FramePacket.decode(payload)) or True
    return tb, (opened[0] if opened else None), frames, config


def sync_frames(frames):
    return [f for f in frames if f.flags & FRAME_FLAG_SYNC_DETECTED]


def run_frames():
    tb, device, frames, config = receiver()
    stop = threading.Event()
    feeder = threading.Thread(target=feed, args=(device, station_iq(config, 3.0, 350_000.0), stop), daemon=True)
    tb.start()
    feeder.start()
    feeder.join(timeout=20)
    time.sleep(1.0)
    stop.set()
    tb.stop()
    tb.wait()
    found = sync_frames(frames)
    report.update(channels=sorted({f.channel_id for f in found}), frames=len(found),
                  spectrum_samples=int(tb.spectrum_tap.processed), overflows=sdr_overflow.overflow_count(),
                  failure=tb.failure)
    device.close()


def run_switch():
    tb, device, frames, config = receiver()
    stop = threading.Event()
    tb.start()
    first = threading.Thread(target=feed, args=(device, station_iq(config, 3.0, 350_000.0), stop), daemon=True)
    first.start()
    first.join(timeout=20)
    time.sleep(1.0)
    report["before"] = sorted({f.channel_id for f in sync_frames(frames)})
    tb.switch_band(BANDS_BY_KEY["154"].center_hz, 28)
    time.sleep(1.0)
    frames.clear()
    second = threading.Thread(target=feed, args=(device, station_iq(config, 3.0, tb.lo_offset, index=19, channels=28), stop),
                              daemon=True)
    second.start()
    second.join(timeout=20)
    time.sleep(1.0)
    stop.set()
    tb.stop()
    tb.wait()
    after = sync_frames(frames)
    report.update(after=sorted({f.channel_id for f in after}), after_frames=len(after), failure=tb.failure)
    device.close()


def run_capture():
    tb, device, _frames, config = receiver()
    stop = threading.Event()
    path = os.path.join(tempfile.mkdtemp(prefix="native-capture-"), "capture.cf32")
    published = []
    feeder = threading.Thread(target=feed, args=(device, station_iq(config, 6.0, 350_000.0), stop), daemon=True)
    tb.start()
    feeder.start()
    time.sleep(1.5)
    tb.start_iq_capture(path, 1.0, publish=published.append)
    time.sleep(3.5)
    stop.set()
    tb.stop()
    tb.wait()
    size = os.path.getsize(path) if os.path.exists(path) else -1
    report.update(bytes=size, seconds_recorded=size / 8 / 800_000.0 if size > 0 else 0,
                  states=[item.get("state") for item in published if isinstance(item, dict)], failure=tb.failure)
    device.close()


def run_fail():
    tb, device, _frames, config = receiver()
    stop = threading.Event()
    feeder = threading.Thread(target=feed, args=(device, station_iq(config, 3.0, 350_000.0), stop), daemon=True)
    runner = threading.Thread(target=tb.run, daemon=True)
    runner.start()
    feeder.start()
    time.sleep(1.0)
    device.fail_now()
    runner.join(timeout=10)
    stop.set()
    report.update(ended=not runner.is_alive(), reason=tb._source.source.failure)
    device.close()


def run_replay():
    config = apply_band(BackendConfig(), "351")
    path = os.path.join(tempfile.mkdtemp(prefix="native-replay-"), "station.cf32")
    rate = config.channelizer.pfb_num_channels * config.channelizer.channel_spacing
    station_iq(config, 3.0, 0.0, rate=rate).tofile(path)
    tb, _device, frames, _config = receiver(lo_offset=0.0, replay=path)
    started = time.monotonic()
    tb.start()
    time.sleep(3.0 + 3.0)
    tb.stop()
    tb.wait()
    found = sync_frames(frames)
    report.update(channels=sorted({f.channel_id for f in found}), frames=len(found), failure=tb.failure,
                  seconds=round(time.monotonic() - started, 1))


def run_dqpsk():
    """Data reception as the GUI starts it: a fixed frequency and the all-channel scan, on the native filters."""
    import argparse
    from core.rf import dqpsk_receiver
    tb, device, frames, config = receiver()
    parser = argparse.ArgumentParser()
    dqpsk_receiver.add_arguments(parser)
    args = parser.parse_args(["--dqpsk-rtcm", "--dqpsk-frequencies", "351.2", "--dqpsk-scan", "--dqpsk-no-save",
                              "--dqpsk-dir", tempfile.mkdtemp(prefix="native-dqpsk-")])
    branches = dqpsk_receiver.attach(tb, args)
    tb.dqpsk_branches = branches
    fixed = branches[0][2]
    scan = list(tb.dqpsk_scanner.branches) if tb.dqpsk_scanner is not None else []
    stop = threading.Event()
    feeder = threading.Thread(target=feed, args=(device, station_iq(config, 3.0, 350_000.0), stop), daemon=True)
    tb.start()
    feeder.start()
    time.sleep(1.0)
    if scan:
        scan[0].assign(tb.rf_freq + tb.freq_offset + 100_000.0, tb.rf_freq + tb.freq_offset)
    feeder.join(timeout=20)
    time.sleep(1.0)
    stop.set()
    tb.stop()
    tb.wait()
    report.update(channels=sorted({f.channel_id for f in sync_frames(frames)}), failure=tb.failure,
                  fixed_samples=int(fixed.offset if hasattr(fixed, "offset") else -1),
                  scan_branches=len(scan), scan_samples=int(scan[0].offset) if scan else -1,
                  idle_scan_samples=int(scan[-1].offset) if len(scan) > 1 else -1)
    dqpsk_receiver.close(branches)
    device.close()


SCENARIOS = {"frames": run_frames, "switch": run_switch, "capture": run_capture, "fail": run_fail,
             "replay": run_replay, "dqpsk": run_dqpsk}

if __name__ == "__main__":
    SCENARIOS[sys.argv[1]]()
    report["gnuradio_loaded"] = any(name == "gnuradio" or name.startswith("gnuradio.") for name in sys.modules)
    print("REPORT " + json.dumps(report), flush=True)
    os._exit(0)      # daemon feeder / C threads: nothing left to wait for
