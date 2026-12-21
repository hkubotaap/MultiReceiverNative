# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""TCP 版 IPC の try_send は決して待たない。

状態の送信(RF受信部のスペクトルなど)と鍵探索の依頼は try_send を使う。以前は送り切るまで
select() で待っていたため、GUI が読むのを1秒止めるだけで RF受信部(SDR があふれる)と
音声サービス(バーストが遅れて届く)が止まり、CPU に余裕があっても処理落ちしていた(2026-10-11)。
"""
import socket
import time

import pytest

from ipc.transport import _tcp


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def pair():
    endpoint = f"127.0.0.1:{free_port()}"
    receiver = _tcp.UdsSeqpacketReceiver(endpoint)
    client = _tcp.UdsSeqpacketClient(endpoint, connect_timeout=2.0)
    yield receiver, client
    client.close()
    receiver.close()


def test_a_reader_that_stops_reading_never_blocks_the_sender(pair):
    receiver, client = pair
    payload = bytes(11_000)               # about one spectrum status
    started = time.monotonic()
    results = [client.try_send(payload) for _ in range(2000)]   # 22 MB, far past any socket buffer
    assert time.monotonic() - started < 2.0
    assert results[0] and not all(results)  # some went out, the rest were dropped instead of waiting


def test_messages_stay_whole_when_some_are_dropped(pair):
    receiver, client = pair
    sent = []
    for index in range(3000):
        payload = index.to_bytes(4, "big") + bytes(20_000)
        if client.try_send(payload):
            sent.append(index)
    received = []
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and (not received or received[-1] != sent[-1]):
        client.flush()
        message = receiver.recv(timeout_ms=50)
        while message is not None:
            assert len(message) == 20_004              # never a torn or merged frame
            received.append(int.from_bytes(message[:4], "big"))
            message = receiver.recv(timeout_ms=0)
    assert received == sent and len(sent) < 3000


def test_flush_finishes_a_partly_sent_message():
    class Socket:
        def __init__(self):
            self.data = bytearray()
            self.room = 10

        def send(self, data):
            if not self.room:
                raise BlockingIOError()
            taken = min(self.room, len(data))
            self.data += bytes(data[:taken])
            self.room -= taken
            return taken

    client = _tcp.UdsSeqpacketClient.__new__(_tcp.UdsSeqpacketClient)
    client.socket = Socket()
    assert client.try_send(b"x" * 30)                  # 10 bytes now, the rest pending
    assert not client.try_send(b"y")                   # dropped while the first is pending
    assert not client.flush()
    client.socket.room = 100
    assert client.flush() and client.socket.data == _tcp._frame(b"x" * 30)
    assert client.try_send(b"z") and client.socket.data.endswith(_tcp._frame(b"z"))
