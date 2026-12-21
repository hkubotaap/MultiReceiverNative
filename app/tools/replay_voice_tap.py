# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Plays a tap file (STD_T98_AUDIO_TAP of the audio service) back as the protocol service and the secret service would send it.

  python tools/replay_voice_tap.py TAP --voice 127.0.0.1:PORT [--secret-result 127.0.0.1:PORT] [--speed 1.0]

It listens on the given endpoints; an audio service (the Python one or audio_service_native.exe) started with
STD_T98_MULTI_VOICE_SOCKET / STD_T98_MULTI_SECRET_RESULT_SOCKET set to them receives the recorded packets with their recorded spacing.
"""
import argparse
import socket
import struct
import time


def read_records(path):
    header = struct.Struct("<cdI")
    with open(path, "rb") as stream:
        while True:
            head = stream.read(header.size)
            if len(head) < header.size:
                return
            kind, at, size = header.unpack(head)
            payload = stream.read(size)
            if len(payload) < size:
                return
            yield kind, at, payload


def listen(endpoint):
    host, _, port = endpoint.rpartition(":")
    server = socket.socket()
    server.bind((host or "127.0.0.1", int(port)))
    server.listen(1)
    return server


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("tap")
    parser.add_argument("--voice", required=True)
    parser.add_argument("--secret-result")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--hold", type=float, default=0.5, help="seconds to keep the connections open after the last packet")
    args = parser.parse_args(argv)
    voice_server = listen(args.voice)
    secret_server = listen(args.secret_result) if args.secret_result else None
    voice, _ = voice_server.accept()
    secret = secret_server.accept()[0] if secret_server else None
    first, started = None, time.time()
    for kind, at, payload in read_records(args.tap):
        first = at if first is None else first
        wait = (at - first) / args.speed - (time.time() - started)
        if wait > 0:
            time.sleep(wait)
        target = voice if kind == b"V" else secret
        if target is not None:
            target.sendall(struct.pack(">I", len(payload)) + payload)
    time.sleep(args.hold)
    voice.close()


if __name__ == "__main__":
    main()
