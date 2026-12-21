# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Full-rate 97ch noise/load regression with all squelches open; no SDR."""
import argparse
from collections import Counter
from dataclasses import replace
import gc
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=15)
    parser.add_argument("--cpu-limit", type=int)
    parser.add_argument("--scan-multiple", type=int, default=1)
    parser.add_argument("--batch-ms", type=float, default=0)
    parser.add_argument("--producer-file")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.cpu_limit is not None:
        os.environ["STD_T98_RF_CPU_LIMIT"] = str(args.cpu_limit)
    for name in ("FRAME", "STATUS"):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            os.environ[f"STD_T98_MULTI_{name}_SOCKET"] = f"127.0.0.1:{probe.getsockname()[1]}"
    import numpy as np
    from gnuradio import blocks
    from core.rf.backend_config import BackendConfig, ChannelizerConfig
    from core.rf.remote_iq import IQServer, IQClient, stream_metadata, client_config
    from std_t98_rf_server import RFServerGraph
    from std_t98_30ch_multi_rf_backend import test3

    config = BackendConfig(channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128))
    config = replace(config, demod=replace(config.demod, squelch_threshold=-100))
    metadata = stream_metadata(config, "cs16-scaled-le")
    if args.producer_file:
        server = IQServer("127.0.0.1", args.port, metadata, "load-test-access-key-0123456789")
        transmitter = RFServerGraph(config, server, args.producer_file, correct_iq=False)
        transmitter.file_source.open(args.producer_file, True)
        transmitter.run()
        return
    rng = np.random.default_rng(81)
    noise = (.2 * (rng.standard_normal(800000) + 1j * rng.standard_normal(800000))).astype("<c8")
    with tempfile.TemporaryDirectory(prefix="t98-open-squelch-") as folder:
        path = Path(folder) / "noise.cf32"
        noise.tofile(path)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        log = open(Path(folder) / "server.log", "w+")
        producer = subprocess.Popen([sys.executable, __file__, "--producer-file", str(path), "--port", str(port)],
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        until = time.monotonic() + 10
        while True:
            try:
                client = IQClient("127.0.0.1", port, "load-test-access-key-0123456789", defer_stream=True)
                break
            except OSError:
                assert producer.poll() is None and time.monotonic() < until
                time.sleep(.05)
        receiver = test3(client_config(metadata), remote_iq=client, correct_iq=False)
        if args.scan_multiple > 1:
            receiver.sync_word_corr.set_output_multiple(args.scan_multiple)
        if args.batch_ms:
            for group, rate in ((receiver.simple_squelch, 6250),
                                (receiver.analog_quadrature_demod, 62500),
                                (receiver.dc_blocker, 62500),
                                (receiver.symbol_sync, 2400)):
                for block in group:
                    block.set_min_noutput_items(max(1, int(rate * args.batch_ms / 1000)))
        sink = blocks.null_sink(8)
        receiver.connect(receiver._remote_source, sink)
        histogram = Counter()
        scanner_seconds = [0.0]
        original = receiver.sync_word_corr.work
        def measured(inputs, outputs):
            started = time.perf_counter()
            histogram[len(inputs[0])] += 1
            result = original(inputs, outputs)
            scanner_seconds[0] += time.perf_counter() - started
            return result
        receiver.sync_word_corr.work = measured
        started = time.monotonic()
        cpu_started = time.process_time()
        peak_delay = 0
        try:
            receiver.start()
            deadline = started + args.seconds
            while time.monotonic() < deadline and not receiver._remote_source.failure:
                time.sleep(.25)
                delay = receiver._remote_source.buffers.queued_bytes() / 6400
                peak_delay = max(peak_delay, delay)
                print(f"elapsed={time.monotonic()-started:.2f}s received={client.samples_received} "
                      f"consumed={sink.nitems_read(0)} backlog={delay:.1f}ms", flush=True)
            elapsed = time.monotonic() - started
            failure = receiver._remote_source.failure
            print(f"CPU={time.process_time()-cpu_started:.2f}s scanner={scanner_seconds[0]:.2f}s "
                  f"calls={sum(histogram.values())} sizes={histogram.most_common(10)} "
                  f"peak_backlog={peak_delay:.1f}ms failure={failure}", flush=True)
            counts = [block.nitems_written(0) for block in receiver.symbol_sync]
            print(f"Recovered symbol counts: min={min(counts)}, max={max(counts)}", flush=True)
            assert failure is None, failure
            assert sink.nitems_read(0) / 800000 > elapsed - .8, (sink.nitems_read(0), elapsed)
        finally:
            receiver._remote_source.close()
            receiver.stop()
            receiver.wait()
            receiver.disconnect_all()
            del receiver
            gc.collect()
            producer.terminate()
            producer.wait(5)
            log.close()


if __name__ == "__main__":
    main()
