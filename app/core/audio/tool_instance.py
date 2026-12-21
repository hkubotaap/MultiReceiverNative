# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Hand a recording to, or just show, an already running 記録確認ツール instead of starting another one.

The tool runs as a resident background process (hidden until asked); ``send_show`` brings its
window up and ``send_open`` additionally selects a recording.

The tool listens on 127.0.0.1 (an ephemeral port) and records the port, its pid and a random
token in ``key_tool_instance.json`` in its data folder, so only a tool showing the same data
folder is reused. The sender writes one JSON line and waits until the tool's GUI thread has
taken the request; a missing, stale or frozen tool makes ``send_open`` return False.
"""
import json
import os
import queue
import secrets
import socket
import threading
from pathlib import Path

INSTANCE_FILE = "key_tool_instance.json"
CONNECT_TIMEOUT_SEC = 0.5
HANDLED_TIMEOUT_SEC = 3.0


def _instance_path(data_dir):
    return Path(data_dir) / INSTANCE_FILE


class InstanceServer:
    """Accepts open requests on a thread; ``take()`` hands them to the GUI thread."""

    def __init__(self, data_dir):
        self.path = _instance_path(data_dir)
        self.token = secrets.token_hex(16)
        self.requests = queue.Queue()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = self._sock.getsockname()[1]
        self._closed = False
        threading.Thread(target=self._serve, name="key-tool-instance", daemon=True).start()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"port": self.port, "pid": os.getpid(), "token": self.token}),
                             encoding="utf-8")
        os.replace(temporary, self.path)

    def _serve(self):
        while not self._closed:
            try:
                connection, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(connection,), daemon=True).start()

    def _handle(self, connection):
        with connection:
            try:
                connection.settimeout(CONNECT_TIMEOUT_SEC + HANDLED_TIMEOUT_SEC)
                line = connection.makefile("rb").readline(65536)
                request = json.loads(line.decode("utf-8"))
                target = request.get("open")
                if request.get("token") != self.token or not (
                        isinstance(target, str) or (target is None and request.get("show") is True)):
                    connection.sendall(b"denied\n")
                    return
                handled = threading.Event()
                self.requests.put((target, handled))
                connection.sendall(b"ok\n" if handled.wait(HANDLED_TIMEOUT_SEC) else b"busy\n")
            except (OSError, ValueError):
                pass

    def take(self):
        """Pending (path or None, handled-event) pairs; None means "just show the window".
        Call from the GUI thread and set each event."""
        items = []
        while True:
            try:
                items.append(self.requests.get_nowait())
            except queue.Empty:
                return items

    def close(self):
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            if json.loads(self.path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                self.path.unlink()
        except (OSError, ValueError):
            pass


def _send(data_dir, payload):
    try:
        info = json.loads(_instance_path(data_dir).read_text(encoding="utf-8"))
        port, pid, token = int(info["port"]), int(info["pid"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=CONNECT_TIMEOUT_SEC) as connection:
            if os.name == "nt":
                # Let the tool raise its window: Windows only lets the foreground process do that.
                try:
                    import ctypes
                    ctypes.windll.user32.AllowSetForegroundWindow(pid)
                except Exception:
                    pass
            connection.settimeout(HANDLED_TIMEOUT_SEC + 1.0)
            connection.sendall((json.dumps({"token": token, **payload}) + "\n").encode("utf-8"))
            return connection.makefile("rb").readline(16).strip() == b"ok"
    except OSError:
        return False


def send_open(data_dir, recording):
    """True when a running tool for ``data_dir`` accepted and started showing ``recording``."""
    return _send(data_dir, {"open": str(recording)})


def send_show(data_dir):
    """True when a running tool for ``data_dir`` accepted and showed its window."""
    return _send(data_dir, {"show": True})


def running(data_dir):
    """Whether a tool for ``data_dir`` is running (its instance file names a live process)."""
    try:
        info = json.loads(_instance_path(data_dir).read_text(encoding="utf-8"))
        return process_alive(int(info["pid"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def process_alive(pid):
    """Whether process ``pid`` is still running (a resident tool follows its parent with this)."""
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True
