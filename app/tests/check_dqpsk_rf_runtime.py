# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Exercise the real GNU Radio DQPSK branch at a different synthetic RF frequency.

Run with radioconda Python and the supplied CU8 path. No SDR is opened.
"""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import json
import numpy as np
from gnuradio import gr, blocks

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.rf.backend_config import BackendConfig, SdrConfig
from core.rf.dqpsk_receiver import attach, close
import core.pipeline.runtime_status as runtime_status


class QuietPublisher:
    def __init__(self, *args, **kwargs):
        pass
    def publish(self, *args, **kwargs):
        return True
    def close(self):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('capture')
    parser.add_argument('--seconds', type=float, default=60)
    args = parser.parse_args()
    runtime_status.StatusPublisher = QuietPublisher
    with TemporaryDirectory(prefix='dqpsk-rf-test-') as temporary:
        temporary = Path(temporary)
        cf32 = temporary / 'replay.cf32'
        remaining = int(args.seconds * 256000) * 2
        with Path(args.capture).open('rb') as source, cf32.open('wb') as out:
            while remaining > 0:
                data = source.read(min(512000, remaining))
                if not data:
                    break
                remaining -= len(data)
                raw = np.frombuffer(data, np.uint8).reshape(-1, 2).astype(np.float32)
                z = ((raw[:, 0] - 127.5) + 1j * (raw[:, 1] - 127.5)) / 128
                out.write(z.astype('<c8').tobytes())
        tb = gr.top_block()
        tb.samp_rate_post_resamp1 = 256000
        tb.rf_freq = 460040000
        tb.freq_offset = 0
        tb.freq_err_offset = 0
        tb.replay = True
        tb.remote_iq = None
        tb.num_channels = 30
        tb.config = BackendConfig(sdr=SdrConfig(center_freq=tb.rf_freq, sample_rate=256000, freq_offset=0))
        source = blocks.file_source(gr.sizeof_gr_complex, str(cf32), False)
        tb._correct_iq = blocks.throttle(gr.sizeof_gr_complex, 256000, True)
        tb.connect(source, tb._correct_iq)
        options = SimpleNamespace(dqpsk_rtcm=True, dqpsk_frequencies='460.000', dqpsk_dir=str(temporary / 'sessions'),
                                  dqpsk_no_iq=True, dqpsk_no_save=False)
        branches = attach(tb, options)
        try:
            tb.start()
            tb.wait()
        finally:
            tb.stop()
            close(branches)
            source.close()
        state = branches[0][2].record.snapshot()
        print(json.dumps({key: state[key] for key in ('frequency_hz', 'packets', 'message_counts', 'pich_valid', 'csm', 'dropped_samples', 'error')}, indent=2))
        assert state['packets'] > 0 and state['csm'] == '123456789'
        assert state['dropped_samples'] == 0 and state['error'] is None
        assert state['frequency_hz'] == 460000000
        if args.seconds == 60:
            assert state['message_counts']['1074'] == 59
            assert state['message_counts']['1094'] == 59
            assert state['message_counts']['1005'] == 6
            assert state['message_counts']['1033'] == 6
            expected = Path(args.capture).parent / 'decoded_351200.rtcm3'
            if expected.exists():
                events = [json.loads(line) for line in (branches[0][2].record.path / 'analysis.jsonl').read_text(encoding='utf-8').splitlines()]
                original = b''.join(bytes.fromhex(event['packet_hex']) for event in events
                                    if event['event'] == 'packet' and event['fields']['message_type'] in (1005, 1033, 1074, 1094))
                assert original == expected.read_bytes()
        print('Real GNU Radio branch passed; RF frequency was remapped to 460 MHz.')
        tb.disconnect_all()
        del source, tb
        import gc
        gc.collect()


if __name__ == '__main__':
    main()
