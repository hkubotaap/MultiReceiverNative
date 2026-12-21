# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native GNU Radio verification with generated IQ; never opens an SDR."""
import os
import gc
import socket
import sys
from pathlib import Path
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    os.environ["STD_T98_MULTI_FRAME_SOCKET"] = f"127.0.0.1:{probe.getsockname()[1]}"
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    os.environ["STD_T98_MULTI_STATUS_SOCKET"] = f"127.0.0.1:{probe.getsockname()[1]}"

import numpy as np
from gnuradio import blocks, gr
from core.rf.correct_iq import CorrectIQ
from core.rf.backend_config import BackendConfig, ChannelizerConfig
from core.rf.remote_iq import IQServer, IQClient, stream_metadata, client_config
from std_t98_rf_server import RFServerGraph
from std_t98_30ch_multi_rf_backend import test3


class DelayedIQSink(gr.sync_block):
    """Make a decoder pause once while the TCP stream must keep receiving."""
    def __init__(self, client):
        gr.sync_block.__init__(self, name="test_decoder_stall", in_sig=[np.complex64], out_sig=[])
        self.client = client
        self.chunks = []
        self.count = 0
        self.paused = False
        self.received_during_pause = 0

    def work(self, inputs, outputs):
        if self.count >= 200000 and not self.paused:
            self.paused = True
            before = self.client.bytes_received
            time.sleep(.4)
            self.received_during_pause = self.client.bytes_received - before
        self.chunks.append(inputs[0].copy())
        self.count += len(inputs[0])
        return len(inputs[0])


def correction_check(enabled):
    rate = 800000
    count = 1200000
    samples = (.25 * np.exp(2j * np.pi * 12000 * np.arange(count) / rate) + .2 + .3j).astype(np.complex64)
    tb = gr.top_block()
    source = blocks.vector_source_c(samples.tolist(), False)
    correction = CorrectIQ(enabled)
    sink = blocks.vector_sink_c()
    tb.connect(source, correction, sink)
    tb.run()
    result = np.asarray(sink.data(), dtype=np.complex64)
    assert len(result) == count, (len(result), count)
    if enabled:
        dc = abs(np.mean(result[-200000:]))
        assert dc < .0002, dc
        assert abs(np.sqrt(np.mean(abs(result[-200000:]) ** 2)) - .25) < .001
        print(f"Native Correct IQ: DC residual {dc:.7f}; tone RMS preserved", flush=True)
    else:
        np.testing.assert_array_equal(result, samples)
        print("Native Correct IQ bypass: every sample unchanged", flush=True)


def network_check(wire_format):
    config = BackendConfig(channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128))
    metadata = stream_metadata(config, wire_format)
    token = "native-test-access-key-0123456789"
    server = IQServer("127.0.0.1", 0, metadata, token)
    count = 6400000  # Eight seconds, including live server/client graph startup.
    samples = (.2 * np.exp(2j * np.pi * 12000 * np.arange(count) / 800000)).astype(np.complex64)
    with tempfile.TemporaryDirectory(prefix="std-t98-native-rf-") as folder:
        path = Path(folder) / "generated.cf32"
        samples.tofile(path)
        transmitter = RFServerGraph(config, server, path, correct_iq=False)
        # Repeat only the generated fixture so a slow graph build cannot reach
        # EOF before subscription; stop after five seconds of client reception.
        transmitter.file_source.open(str(path), True)
        transmitter.start()
        transmitter.flowgraph_started.set()
        prepared_at = time.monotonic()
        client = IQClient("127.0.0.1", server.port, token, defer_stream=True)
        client.endpoint = f"127.0.0.1:{server.port}"
        receiver = test3(client_config(metadata), remote_iq=client, correct_iq=False)
        received = DelayedIQSink(client)
        receiver.connect(receiver._remote_source, received)
        try:
            # A real server is already broadcasting while the client's 97ch
            # graph is prepared. This order used to fill its TCP send queue.
            time.sleep(1)
            assert server.sample_index > 0 and server.snapshot()["clients"] == 0
            assert server.snapshot()["overruns"] == 0
            print(f"97ch graph ready after {time.monotonic() - prepared_at:.2f}s; "
                  f"server sample {server.sample_index}; starting receive", flush=True)
            receiver.start()
            receiver.flowgraph_started.set()
            # Verify five seconds of uninterrupted full-rate reception after
            # joining a server that was already running during graph creation.
            deadline = time.monotonic() + 15
            while client.samples_received < 4000000:
                assert time.monotonic() < deadline, (client.bytes_received, server.snapshot())
                assert not receiver._remote_source.failure, receiver._remote_source.failure
                time.sleep(.02)
            transmitter.stop()
            transmitter.wait()
            # Flush the bounded TCP queue before closing the stream.
            last_sample = server.sample_index
            while client.next_sample != last_sample:
                assert time.monotonic() < deadline, (client.next_sample, last_sample, server.snapshot())
                assert not receiver._remote_source.failure, receiver._remote_source.failure
                time.sleep(.02)
            assert server.snapshot()["overruns"] == 0, server.snapshot()
            server.close()
            receiver.wait()
            result = np.concatenate(received.chunks)
            first_sample = client.next_sample - client.samples_received
            assert first_sample > 0
            expected = samples[np.arange(first_sample, client.next_sample) % count]
            assert len(result) == len(expected)
            if wire_format == "cf32-le":
                np.testing.assert_array_equal(result, expected)
                quality = "exact IQ"
            else:
                error = result - expected
                assert np.max(np.abs(error)) < .000005
                snr = 20 * np.log10(np.sqrt(np.mean(np.abs(expected) ** 2)) /
                                     np.sqrt(np.mean(np.abs(error) ** 2)))
                assert snr > 90, snr
                assert client.bytes_received < len(result) * 4.01
                quality = f"{snr:.1f} dB quantization SNR"
            assert received.paused and received.received_during_pause > 800000, received.received_during_pause
            assert not hasattr(receiver, "_source")
            print(f"Native live RF server ({wire_format}) -> delayed 97ch client: {len(result)} samples, {quality}, "
                  f"{received.received_during_pause} bytes received during 400ms decoder stall; "
                  "no overruns, no SDR opened", flush=True)
        finally:
            receiver._remote_source.close()
            receiver.stop()
            receiver.wait()
            transmitter.stop()
            transmitter.wait()
            transmitter.file_source.close()
            server.close()
            transmitter.disconnect_all()
            receiver.disconnect_all()
            del transmitter, receiver
            gc.collect()


def live_correction_check():
    count = 2000000
    pattern = (.25 * np.exp(2j * np.pi * 12000 * np.arange(800) / 800000) + .2 + .3j).astype(np.complex64)
    tb = gr.top_block()
    source = blocks.vector_source_c(pattern.tolist(), True)
    head = blocks.head(gr.sizeof_gr_complex, count)
    throttle = blocks.throttle(gr.sizeof_gr_complex, 800000, True, 0)
    correction = CorrectIQ(False)
    sink = blocks.vector_sink_c()
    tb.connect(source, head, throttle, correction, sink)
    try:
        tb.start()
        time.sleep(.35)
        correction.set_enabled(True)
        time.sleep(.35)
        correction.set_enabled(False)
        time.sleep(.35)
        correction.set_enabled(True)
        time.sleep(.35)
        correction.set_enabled(False)
        tb.wait()
        result = np.asarray(sink.data(), dtype=np.complex64)
        assert len(result) == count, (len(result), count)
        expected = np.tile(pattern, count // len(pattern))
        np.testing.assert_array_equal(result[-200000:], expected[-200000:])
        print("Native live Correct IQ switching: sample count/time preserved; final bypass exact", flush=True)
    finally:
        tb.stop()
        tb.wait()


correction_check(False)
correction_check(True)
live_correction_check()
network_check("cf32-le")
network_check("cs16-scaled-le")
