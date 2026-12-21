# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Own the receiver stack outside any GUI; no SDR is opened until start."""
import argparse
import json
import os
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ready-file', type=Path, required=True)
    parser.add_argument('--mock', action='store_true')
    parser.add_argument('--follower', action='store_true', help='follow the C++ controller: it owns the stack and feeds its status in')
    parser.add_argument('--parent-pid', type=int)
    args = parser.parse_args()
    library = Path(sys.executable).parent / 'Library/bin'
    handles = []
    if library.is_dir():
        os.environ['PATH'] = str(library) + os.pathsep + os.environ.get('PATH', '')
        if hasattr(os, 'add_dll_directory'):
            handles.append(os.add_dll_directory(str(library)))
    from core.ui.controller import Controller, ControllerServer
    if args.follower:
        import collections
        import queue
        from core.ui.follower_stack import RemoteSupervisor
        inbox, calls = collections.deque(maxlen=20000), queue.Queue()
        controller = Controller(ROOT, factory=lambda *a, **kw: RemoteSupervisor(kw['backend_args'], calls, inbox), holder_check=lambda: [])
        controller.follower_inbox, controller.follower_calls = inbox, calls
    else:
        controller = Controller(ROOT, mock=args.mock)
    if args.parent_pid and os.name == 'nt':
        # Keep a handle to the actual parent, avoiding PID reuse when it exits.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, args.parent_pid)
        if not handle:
            raise RuntimeError('Native launcher no longer exists')
        def watch_parent():
            try:
                while not controller.closed.is_set():
                    result = kernel.WaitForSingleObject(handle, 200)
                    if result != 258:  # WAIT_TIMEOUT
                        controller.closed.set()
                        return
            finally:
                kernel.CloseHandle(handle)
        threading.Thread(target=watch_parent, daemon=True).start()
    server = ControllerServer(controller)
    data = json.dumps(dict(host='127.0.0.1', port=server.port, token=controller.token, pid=os.getpid()))
    staging = args.ready_file.with_suffix('.part')
    staging.write_text(data, encoding='utf-8')
    os.replace(staging, args.ready_file)
    server.run()


if __name__ == '__main__':
    main()
