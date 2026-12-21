# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live check of the C protocol service against this one (STD_T98_PROTOCOL_SHADOW=1).

The RF backend's frame endpoint serves one client, so the C service (native_ui/src/protocol_service.c, the
loop of protocol_service.exe) cannot listen alongside. Instead the Python service hands it every frame
packet and poll tick with the same time, and compares what both send: each voice burst packet byte for
byte, each status text. The C side is told the audio service's answer to each voice burst Python sent, so
the two stay in step. Counts go to %TEMP%/std-t98-protocol-shadow.log once a minute, with the first
differences in full. Nothing the C side produces leaves the process.
"""
import ctypes
import json
from pathlib import Path
import tempfile
import time

_APP = Path(__file__).resolve().parents[2]
_SEND = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
_PUBLISH = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
LOG_INTERVAL_SEC = 60.0
MAX_LOGGED_DIFFERENCES = 20


def _library():
    manifest = _APP / "core" / "native" / "protocol_core.json"
    lib = ctypes.CDLL(str(manifest.parent / json.loads(manifest.read_text(encoding="utf-8"))["library"]))
    vp = ctypes.c_void_p
    lib.pc_service_new.restype = vp
    lib.pc_service_new.argtypes = [_SEND, _PUBLISH, vp, ctypes.c_double, ctypes.c_char_p]
    lib.pc_service_frame.argtypes = [vp, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_double]
    lib.pc_service_tick.argtypes = [vp, ctypes.c_double]
    lib.pc_load_ralcwi_checks.argtypes = [ctypes.c_char_p]
    lib.pc_load_ambe_fec.argtypes = [ctypes.c_char_p]
    return lib


class _Publisher:
    """The engine's status publisher, noting each text as StatusPacket.from_dict encodes it."""

    def __init__(self, publisher, outputs):
        self.publisher, self.outputs = publisher, outputs

    def publish(self, channel_id=0, payload_dict=None):
        text = json.dumps(payload_dict or {}, separators=(",", ":"), ensure_ascii=True)
        self.outputs.append(("status", channel_id, text))
        return self.publisher.publish(channel_id=channel_id, payload_dict=payload_dict)


class Shadow:
    def __init__(self, engine, now, log_path=None):
        self.path = Path(log_path) if log_path else Path(tempfile.gettempdir()) / "std-t98-protocol-shadow.log"
        self.lib = lib = _library()
        vendor = _APP / "vendor"
        self.setup = {"ralcwi_checks": lib.pc_load_ralcwi_checks(str(vendor / "ralcwi" / "ralcwi_v1.npz").encode()),
                      "ambe_fec": next((name for name in ("_ambe2phaseshelf.dll", "_ambe2cshelf.dll")
                                        if lib.pc_load_ambe_fec(str(vendor / "ambe2" / name).encode()) == 0), None)}
        self.python, self.native, self.answers = [], [], []
        self.native_sends = 0
        self._send = _SEND(self._native_send)
        self._publish = _PUBLISH(lambda channel, text, size, _context: self.native.append(
            ("status", channel, ctypes.string_at(text, size).decode("ascii"))))
        self.service = lib.pc_service_new(self._send, self._publish, None, now, None)   # no flywheel log of its own
        send = engine.send_voice

        def python_send(data):
            answer = send(data)
            self.python.append(("voice", bytes(data)))
            self.answers.append(bool(answer))
            return answer
        engine.send_voice = python_send
        engine.publisher = _Publisher(engine.publisher, self.python)
        self.counts = {"frames": 0, "ticks": 0, "voice": 0, "status": 0, "differences": 0, "declined": 0}
        self.logged = 0
        self.next_log_at = time.monotonic() + LOG_INTERVAL_SEC
        self._write(f"start {json.dumps(self.setup)}")

    def _native_send(self, data, size, _context):
        self.native.append(("voice", ctypes.string_at(data, size)))
        index = self.native_sends
        self.native_sends += 1
        return int(self.answers[index]) if index < len(self.answers) else 0

    def frame(self, payload, now, python_result):
        result = self.lib.pc_service_frame(self.service, payload, len(payload), now)
        self.counts["frames"] += 1
        if result < 0:
            self.counts["declined"] += 1
        self._compare("frame", payload, result, python_result)

    def tick(self, now, python_result):
        result = self.lib.pc_service_tick(self.service, now)
        self.counts["ticks"] += 1
        self._compare("tick", b"", result, python_result)
        if time.monotonic() >= self.next_log_at:
            self.next_log_at = time.monotonic() + LOG_INTERVAL_SEC
            self._write(" ".join(f"{k}={v}" for k, v in self.counts.items()))

    def _compare(self, what, payload, result, python_result):
        for item in self.python:
            self.counts["voice" if item[0] == "voice" else "status"] += 1
        same = self.python == self.native and (result < 0 or bool(result) == bool(python_result))
        if not same:
            self.counts["differences"] += 1
            if self.logged < MAX_LOGGED_DIFFERENCES:
                self.logged += 1
                self._write(json.dumps({"difference": what, "payload": payload.hex(), "python_result": bool(python_result),
                                        "c_result": result, "python": [_show(i) for i in self.python],
                                        "c": [_show(i) for i in self.native]}))
        self.python.clear()
        self.native.clear()
        # both sides have now sent the same number of voice bursts (or the difference is logged): keep in step
        self.answers.clear()
        self.native_sends = 0

    def _write(self, line):
        try:
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
        except OSError:
            pass


def _show(item):
    return [item[0], item[1].hex()] if item[0] == "voice" else list(item)
