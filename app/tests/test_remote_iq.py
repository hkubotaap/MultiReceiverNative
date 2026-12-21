# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import queue
import socket
import threading
import time
from dataclasses import replace
import numpy as np
import pytest

from core.rf.backend_config import BackendConfig, ChannelizerConfig, load_config_file
from core.rf.remote_iq import (BLOCK_BYTES, HEADER, IQBuffer, IQServer, IQClient, client_config,
                              stream_metadata, fetch_metadata, write_client_profile, encode_iq, decode_iq)

TOKEN = "test-access-key-0123456789"


@pytest.mark.parametrize("amplitude", [0.0, 1e-8, .001, .8, 5.0])
def test_scaled_16bit_preserves_level_and_has_bounded_error(amplitude):
    phase = np.arange(8192) * .1234
    samples = (amplitude * (np.sin(phase) + 1j * np.cos(phase))).astype("<c8")
    encoded = encode_iq(samples.tobytes(), "cs16-scaled-le")
    decoded = np.frombuffer(decode_iq(encoded, "cs16-scaled-le"), dtype="<c8")
    assert len(encoded) == samples.nbytes // 2 + 4
    assert len(decoded) == len(samples)
    assert np.max(np.abs(decoded - samples)) <= amplitude / 32767 + 1e-15
    if amplitude:
        error_rms = np.sqrt(np.mean(np.abs(decoded - samples) ** 2))
        assert error_rms / amplitude < 2e-5
    else:
        np.testing.assert_array_equal(decoded, samples)


def test_compact_packets_reject_invalid_lengths_scale_and_non_finite_samples():
    import struct
    for payload in (b"\0" * 4, b"\0" * 9, struct.pack("<fhh", float("nan"), 1, 2),
                    struct.pack("<fhh", 0, 1, 2), struct.pack("<fhh", -1, 1, 2)):
        with pytest.raises(ValueError):
            decode_iq(payload, "cs16-scaled-le")
    with pytest.raises(ValueError, match="Non-finite"):
        encode_iq(np.array([complex(float("nan"), 0)], dtype="<c8").tobytes(), "cs16-scaled-le")


def test_compact_tcp_broadcast_halves_wire_bytes_and_keeps_sample_sequence():
    metadata = stream_metadata(BackendConfig(), "cs16-scaled-le")
    server = IQServer("127.0.0.1", 0, metadata, TOKEN)
    client = IQClient("127.0.0.1", server.port, TOKEN)
    try:
        wait_for(lambda: server.snapshot()["clients"] == 1)
        samples = (.1 * np.exp(1j * np.arange(9000) * .017)).astype("<c8")
        server.publish(samples)
        received = np.frombuffer(client.receive() + client.receive(), dtype="<c8")
        assert np.max(np.abs(received - samples)) < 4e-6
        assert client.next_sample == client.samples_received == len(samples)
        assert client.bytes_received == samples.nbytes // 2 + 8
        assert client_config(client.metadata).channelizer == BackendConfig().channelizer
    finally:
        client.close()
        server.close()


@pytest.mark.parametrize("amplitude", [0.0, 1e-8, .001, .8, 5.0])
def test_scaled_8bit_quarters_float_bytes_with_bounded_error(amplitude):
    phase = np.arange(8192) * .1234
    samples = (amplitude * (np.sin(phase) + 1j * np.cos(phase))).astype("<c8")
    encoded = encode_iq(samples.tobytes(), "cs8-scaled")
    decoded = np.frombuffer(decode_iq(encoded, "cs8-scaled"), dtype="<c8")
    assert len(encoded) == samples.nbytes // 4 + 4
    assert len(decoded) == len(samples)
    assert np.max(np.abs(decoded - samples)) <= amplitude / 127 * 0.5 * 1.0001 * np.sqrt(2) + 1e-15
    if not amplitude:
        np.testing.assert_array_equal(decoded, samples)


def test_8bit_packets_reject_invalid_scale_and_non_finite_samples():
    import struct
    for payload in (b"\0" * 4, struct.pack("<fbb", float("nan"), 1, 2), struct.pack("<fbb", 0, 1, 2),
                    struct.pack("<fbbb", 1, 1, 2, 3)):
        with pytest.raises(ValueError):
            decode_iq(payload, "cs8-scaled")
    with pytest.raises(ValueError, match="Non-finite"):
        encode_iq(np.array([complex(float("nan"), 0)], dtype="<c8").tobytes(), "cs8-scaled")


def test_8bit_tcp_broadcast_keeps_sample_sequence():
    metadata = stream_metadata(BackendConfig(), "cs8-scaled")
    server = IQServer("127.0.0.1", 0, metadata, TOKEN)
    client = IQClient("127.0.0.1", server.port, TOKEN)
    try:
        wait_for(lambda: server.snapshot()["clients"] == 1)
        samples = (.1 * np.exp(1j * np.arange(9000) * .017)).astype("<c8")
        server.publish(samples)
        received = np.frombuffer(client.receive() + client.receive(), dtype="<c8")
        assert np.max(np.abs(received - samples)) < .1 / 127
        assert client.next_sample == client.samples_received == len(samples)
        assert client.bytes_received == samples.nbytes // 4 + 8
        assert client_config(client.metadata).channelizer == BackendConfig().channelizer
    finally:
        client.close()
        server.close()


def wait_for(predicate):
    until = time.monotonic() + 3
    while not predicate():
        if time.monotonic() >= until:
            raise AssertionError("Timed out waiting for RF client")
        time.sleep(.005)


@pytest.fixture
def server():
    server = IQServer("127.0.0.1", 0, stream_metadata(BackendConfig()), TOKEN)
    yield server
    server.close()


def test_iq_broadcast_preserves_every_sample_for_multiple_clients(server):
    clients = [IQClient("127.0.0.1", server.port, TOKEN) for _ in range(2)]
    try:
        wait_for(lambda: server.snapshot()["clients"] == 2)
        data = np.arange(9000, dtype=np.float32).astype("<c8") * (1 + .5j)
        server.publish(data)
        for client in clients:
            received = client.receive() + client.receive()
            np.testing.assert_array_equal(np.frombuffer(received, dtype="<c8"), data)
            assert client.next_sample == len(data)
        assert all(client.metadata == server.metadata for client in clients)
    finally:
        for client in clients:
            client.close()


def test_metadata_probe_does_not_subscribe_and_wrong_key_is_rejected(server):
    assert fetch_metadata("127.0.0.1", server.port, TOKEN) == server.metadata
    assert server.snapshot()["clients"] == 0
    with pytest.raises((ConnectionError, OSError)):
        IQClient("127.0.0.1", server.port, "different-access-key-0123456789")
    assert server.snapshot()["clients"] == 0


def test_new_client_receives_only_iq_published_after_subscription(server):
    server.publish(b"\x01" * 80000)
    client = IQClient("127.0.0.1", server.port, TOKEN)
    try:
        wait_for(lambda: server.snapshot()["clients"] == 1)
        server.publish(b"\x02" * 8000)
        assert client.receive() == b"\x02" * 8000
        assert client.bytes_received == 8000
        assert client.next_sample == 11000
    finally:
        client.close()


def test_small_packet_bursts_do_not_disconnect_a_fast_receiver(server):
    client = IQClient("127.0.0.1", server.port, TOKEN)
    received = bytearray()
    errors = []
    done = threading.Event()
    payload = np.arange(40000, dtype=np.float32).astype("<c8").tobytes()
    def drain():
        try:
            while len(received) < len(payload) * 20:
                received.extend(client.receive())
        except Exception as exc:
            errors.append(str(exc))
        finally:
            done.set()
    reader = threading.Thread(target=drain)
    reader.start()
    try:
        wait_for(lambda: server.snapshot()["clients"] == 1)
        # 800kS/s arrives in 50ms batches of small scheduler buffers. Packet
        # count limits used to disconnect on the very first batch, even here
        # with a fast reader on the same PC and sufficient byte capacity.
        for _ in range(20):
            for offset in range(0, len(payload), 4000):
                server.publish(payload[offset:offset + 4000])
            time.sleep(.05)
            assert server.snapshot()["overruns"] == 0
        assert done.wait(3)
        assert errors == []
        assert received == payload * 20
    finally:
        client.close()
        reader.join(3)


def test_byte_buffer_limit_and_stop_wakeup():
    buffers = IQBuffer(32)
    for _ in range(4):
        buffers.put_nowait(b"a" * 8)
    with pytest.raises(queue.Full):
        buffers.put_nowait(b"b")
    assert buffers.queued_bytes() == 32
    assert buffers.get() == b"a" * 8
    assert buffers.queued_bytes() == 24
    buffers.fail("stopped", discard=True)
    assert buffers.queued_bytes() == 0
    with pytest.raises(ConnectionError, match="stopped"):
        buffers.get()


def test_server_reports_buffer_overrun_reason_at_packet_boundary():
    server = IQServer("127.0.0.1", 0, stream_metadata(BackendConfig()), TOKEN, queue_blocks=1)
    client = IQClient("127.0.0.1", server.port, TOKEN)
    try:
        wait_for(lambda: server.snapshot()["clients"] == 1)
        buffers = next(iter(server.clients.values()))
        with buffers.condition:
            server.publish(bytes(BLOCK_BYTES))
            server.publish(bytes(8))
        with pytest.raises(ConnectionError, match="server send buffer full"):
            client.receive()
        assert server.snapshot()["overruns"] == 1
        assert "send buffer full" in server.snapshot()["last_disconnect"]
    finally:
        client.close()
        server.close()


def test_delayed_graph_preparation_does_not_subscribe_to_live_iq(server):
    stop = threading.Event()
    payload = np.arange(8192, dtype=np.float32).astype("<c8").tobytes()
    def produce():
        while not stop.wait(.01):
            server.publish(payload)
    producer = threading.Thread(target=produce)
    producer.start()
    client = IQClient("127.0.0.1", server.port, TOKEN, defer_stream=True)
    try:
        # Previously a one-second graph build filled the send queue and closed
        # this connection before the GNU Radio source could read its first IQ.
        time.sleep(1)
        assert server.sample_index >= 8192 * 32
        assert server.snapshot()["clients"] == 0
        assert server.snapshot()["overruns"] == 0
        np.testing.assert_array_equal(np.frombuffer(client.receive(), dtype="<c8"),
                                      np.frombuffer(payload, dtype="<c8"))
        first_sample = client.next_sample
        assert first_sample > 8192 * 32  # Stream starts at the current RF time.
        for _ in range(10):
            assert client.receive() == payload
        assert client.next_sample == first_sample + 8192 * 10
        assert server.snapshot()["overruns"] == 0
    finally:
        stop.set()
        producer.join()
        client.close()


def test_deferred_client_rejects_changed_server_geometry(server):
    client = IQClient("127.0.0.1", server.port, TOKEN, defer_stream=True)
    try:
        server.metadata = dict(server.metadata, center_freq=352000000)
        with pytest.raises(ValueError, match="configuration changed"):
            client.receive()
    finally:
        client.close()


def test_closing_deferred_client_never_subscribes(server):
    client = IQClient("127.0.0.1", server.port, TOKEN, defer_stream=True)
    client.close()
    with pytest.raises(ConnectionError, match="client closed"):
        client.receive()
    assert server.snapshot()["clients"] == 0


def test_client_rejects_discontinuity_and_oversized_packets():
    left, right = socket.socketpair()
    client = IQClient.__new__(IQClient)
    client.sock = left
    client.next_sample = None
    client.bytes_received = 0
    try:
        right.sendall(HEADER.pack(b"I", 8, 4) + b"\0" * 8)
        assert client.receive() == b"\0" * 8
        right.sendall(HEADER.pack(b"I", 8, 6) + b"\0" * 8)
        with pytest.raises(ValueError, match="discontinuity"):
            client.receive()
        client.next_sample = None
        right.sendall(HEADER.pack(b"I", BLOCK_BYTES + 8, 0))
        with pytest.raises(ValueError, match="packet"):
            client.receive()
    finally:
        left.close()
        right.close()


def test_metadata_drives_client_profile_without_hardware_calibration(tmp_path):
    config = replace(BackendConfig(), channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128))
    metadata = stream_metadata(config)
    path = tmp_path / "remote.toml"
    remote = write_client_profile(path, metadata)
    assert load_config_file(path) == remote
    assert remote.sdr.driver == "remote" and remote.sdr.sample_rate == 800000
    assert remote.sdr.resolved_freq_err_offset() == 0 and not remote.sdr.resolved_auto_gain()
    with pytest.raises(ValueError):
        client_config(dict(metadata, sample_rate=799999))
    with pytest.raises(ValueError):
        client_config(dict(metadata, channelizer=dict(metadata["channelizer"], num_channels=10000)))


def test_a_silent_server_is_reported_with_what_to_check():
    server = IQServer("127.0.0.1", 0, stream_metadata(BackendConfig(), "cs8-scaled"), TOKEN)
    client = IQClient("127.0.0.1", server.port, TOKEN, timeout=.3)
    try:
        with pytest.raises(ConnectionError, match="データが届きません"):
            client.receive()                     # subscribed, but the server never publishes IQ
    finally:
        client.close()
        server.close()
