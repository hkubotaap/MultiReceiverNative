# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ loopback transport (controller_transport.exe) against ipc/transport/_tcp.py, in both directions:
the C++ receiver takes what Python clients send, the C++ push server sends what a Python client receives."""
from pathlib import Path
import os
import socket
import subprocess
import threading
import time

import pytest

from ipc.transport import _tcp

NATIVE = Path(__file__).resolve().parents[2] / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_transport.exe", NATIVE / "build" / "controller_transport.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="controller_transport.exe is not built")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start(mode, port, *extra):
    process = subprocess.Popen([str(EXE), mode, f"127.0.0.1:{port}", *extra], stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True)
    assert process.stdout.readline().strip() == "READY"
    return process


def framed(payload):
    return len(payload).to_bytes(4, "big") + payload


def test_receiver_takes_every_message_from_every_client():
    port = free_port()
    process = start("receive", port, "5")
    payloads = {name: [bytes([name]) + os.urandom(n) for n in (0, 1, 7, 4000, 70000, 300000)] for name in (1, 2, 3)}

    def python_client(name):
        client = _tcp.UdsSeqpacketClient(f"127.0.0.1:{port}")
        for payload in payloads[name]:
            client.send(payload)
            time.sleep(0.01)
        time.sleep(0.3)
        client.close()

    def raw_client():   # messages written in pieces, a length prefix split across writes
        with socket.create_connection(("127.0.0.1", port)) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for payload in payloads[3]:
                data = framed(payload)
                for start_at in range(0, min(len(data), 12), 3):   # the prefix and the first bytes, three at a time
                    sock.sendall(data[start_at:start_at + 3])
                    time.sleep(0.005)
                for start_at in range(12, len(data), 4096):
                    sock.sendall(data[start_at:start_at + 4096])
            time.sleep(0.3)

    def hostile_client():   # a length prefix beyond the cap: the C++ receiver drops this client and keeps the others
        with socket.create_connection(("127.0.0.1", port)) as sock:
            sock.sendall((64 * 1024 * 1024 + 1).to_bytes(4, "big") + b"x")
            time.sleep(0.3)

    collected = []
    # the tool writes every message it takes to its stdout: read it while the clients send, or the pipe fills and it stops reading
    collector = threading.Thread(target=lambda: collected.append(process.stdout.read()))
    collector.start()
    threads = [threading.Thread(target=python_client, args=(1,)), threading.Thread(target=python_client, args=(2,)),
               threading.Thread(target=raw_client), threading.Thread(target=hostile_client)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    collector.join(timeout=20)
    process.wait(timeout=15)
    lines = collected[0].split()
    assert lines[-2] == "CLIENTS" and int(lines[-1]) <= 3                     # the hostile client was dropped
    received = {1: [], 2: [], 3: []}
    for line in lines[:-2]:
        message = bytes.fromhex(line)
        received[message[0]].append(message)
    assert received == payloads                                                # per client, in order, none lost


def test_push_server_sends_to_the_one_client():
    port = free_port()
    process = start("serve", port)

    def send(payload):
        process.stdin.write(payload.hex() + "\n")
        process.stdin.flush()
        return process.stdout.readline().strip()

    assert send(b"before anyone connects") == "0"
    client = _tcp.UdsSeqpacketClient(f"127.0.0.1:{port}")
    time.sleep(0.2)
    payloads = [b"", b"a", os.urandom(5000), os.urandom(3 * 1024 * 1024)]
    received = []

    def read_all():
        for _ in payloads:
            received.append(client.recv(max_size=4 * 1024 * 1024))

    reader = threading.Thread(target=read_all)
    reader.start()
    for payload in payloads:
        assert send(payload) == "1"
    # what a send could not hand to the socket waits for the next send (as in the Python server): keep nudging
    for _ in range(200):
        if not reader.is_alive():
            break
        send(b"n")
        time.sleep(0.02)
    reader.join(timeout=5)
    assert received == payloads
    client.close()
    process.stdin.close()
    process.wait(timeout=10)


def test_push_server_drops_a_client_that_does_not_read():
    port = free_port()
    process = start("serve", port)
    stalled = socket.create_connection(("127.0.0.1", port))      # connected, never reads
    time.sleep(0.2)
    results = []
    for _ in range(40):                                           # 40 x 1 MiB: well beyond the socket buffers and the 8 MiB backlog
        process.stdin.write((b"z" * (1024 * 1024)).hex() + "\n")
        process.stdin.flush()
        results.append(process.stdout.readline().strip())
        if results[-1] == "0":
            break
    assert results[0] == "1" and results[-1] == "0"               # the first goes out, the stalled client is dropped
    stalled.close()
    process.stdin.close()
    process.wait(timeout=20)


def test_receiver_refuses_a_port_that_is_in_use():
    port = free_port()
    holder = start("receive", port, "2")
    second = subprocess.run([str(EXE), "receive", f"127.0.0.1:{port}", "1"], capture_output=True, timeout=10)
    assert second.returncode == 1 and b"already in use" in second.stderr
    holder.communicate(timeout=10)
