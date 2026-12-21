# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Simultaneous signals on both T99 groups and all four MLIT survey segments."""
import collections
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

os.environ['STD_T98_NO_GR'] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
bundled_dlls = Path(__file__).resolve().parents[2] / 'python/Library/bin'
dll_directory = os.add_dll_directory(str(bundled_dlls)) if os.name == 'nt' and bundled_dlls.is_dir() else None
import numpy as np
from core.rf.backend_config import BackendConfig, SdrConfig, DemodConfig, apply_band, derive_rates
from core.rf.channel_plan import BANDS_BY_KEY
from ipc.message_schema import FramePacket, FRAME_FLAG_SYNC_DETECTED
import std_t98_30ch_multi_rf_backend as backend


def main():
    program = Path(sys.argv[1])
    key = sys.argv[2] if len(sys.argv) > 2 else 't99'
    band = BANDS_BY_KEY[key]
    expected = set(range(1, 19)) if key == 't99' else {1, 97, 98, 194, 195, 291, 292, 305}
    config = apply_band(BackendConfig(sdr=SdrConfig(driver='hackrf', freq_err_offset=0),
                                    demod=DemodConfig(squelch_threshold=-60)), key)
    rates = derive_rates(config.sdr, config.channelizer)
    rate, seconds = rates.samp_rate_post_resamp1, 2.5
    rng = np.random.default_rng(99)
    sync = np.array([-3, 1, -3, 3, -3, -3, 3, 3, -1, 3])
    signals = []
    for c in band.channels:
        if c.slot_id not in expected:
            continue
        symbols = rng.choice([-3, -1, 1, 3], (34, 192))
        symbols[:, :len(sync)] = sync
        up = 64
        smooth = np.convolve(np.repeat(symbols.ravel(), up), np.hanning(up) / np.hanning(up).sum(), mode='same')
        phase = np.cumsum(smooth * 315.0) * (2 * np.pi / (2400 * up))
        signals.append((c.frequency_hz - config.sdr.center_freq, phase))
    with tempfile.TemporaryDirectory(prefix='t99-wideband-') as directory:
        directory = Path(directory)
        capture = directory / 'all18.cf32'
        with capture.open('wb') as stream:
            for start in range(0, int(rate * seconds), 320000):
                t = np.arange(start, min(start + 320000, int(rate * seconds))) / rate
                iq = np.zeros(len(t), np.complex64)
                x = t * (2400 * 64)
                lo = x.astype(np.int64)
                fraction = x - lo
                for offset, phase in signals:
                    angle = phase[lo] * (1 - fraction) + phase[lo + 1] * fraction + 2 * np.pi * offset * t
                    iq += (0.02 * np.exp(1j * angle)).astype(np.complex64)
                iq.tofile(stream)
        class Transport:
            def send(self, payload):
                return True
            def close(self):
                pass
        tb = backend.test3(config=config, replay=str(capture), c_chanbank=True, c_frontend=True,
                           frame_transport=Transport(), quiet=True)
        plan = directory / 'plan.json'
        plan.write_text(json.dumps(tb.pipeline_plan()), encoding='utf-8')
        assert tb.chain_count == band.count
        python_counts = collections.Counter()
        def received(payload):
            packet = FramePacket.decode(payload)
            if packet.flags & FRAME_FLAG_SYNC_DETECTED:
                python_counts[packet.channel_id] += 1
            return True
        tb.sync_word_corr.transport.send = received
        with capture.open('rb') as stream:
            while len(chunk := np.fromfile(stream, np.complex64, count=320000)):
                tb.frontend_block.feed(0, chunk)
        frames = directory / 'frames.bin'
        app = Path(__file__).resolve().parents[1]
        dlls = app.parent / 'python/Library/bin'
        env = dict(os.environ, PATH=str(dlls) + os.pathsep + os.environ.get('PATH', ''))
        result = subprocess.run([str(program), '--plan', str(plan), '--replay', str(capture), '--sample-clock',
                                 '--frames-out', str(frames)], capture_output=True, timeout=120, env=env)
        assert result.returncode == 0, result.stderr.decode(errors='replace')
        native_counts = collections.Counter()
        with frames.open('rb') as stream:
            while size := stream.read(4):
                packet = FramePacket.decode(stream.read(struct.unpack('<I', size)[0]))
                if packet.flags & FRAME_FLAG_SYNC_DETECTED:
                    native_counts[packet.channel_id] += 1
        for counts in (python_counts, native_counts):
            assert set(counts) == expected, counts
            assert min(counts.values()) >= 15, counts
        print('REPORT ' + json.dumps(dict(python=python_counts, native=native_counts)))


if __name__ == '__main__':
    main()
