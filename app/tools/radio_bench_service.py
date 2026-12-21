# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The radio bench (音声設定「無線機の接続」) as a helper process of the C++ controller.

Started when the tab is opened and ended when it is closed. One JSON object per line on stdin:
  {"id": n, "op": "view|devices|setting|meter|test|status|quit", "values": {...}, ...}
and one per line on stdout: {"id": n, "ok": true, "status": {...}, "audio": {...}} or {"id": n, "ok": false, "error": "..."},
plus {"event": "status", "status": {...}} whenever the device lists, the meter or the test sound changed it.
``values`` is the audio settings with the running channels' ``frequencies``.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ui.radio_bench_host import RadioBench


def main():
    sound_devices = None
    if os.environ.get('STD_T98_RADIO_FAKE_SD'):   # tests: a Python file standing in for PortAudio
        import importlib.util
        spec = importlib.util.spec_from_file_location('radio_fake_sd', os.environ['STD_T98_RADIO_FAKE_SD'])
        sound_devices = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sound_devices)
    bench = RadioBench(sound_devices)
    out_lock = threading.Lock()

    def emit(payload):
        with out_lock:
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + '\n')
            sys.stdout.flush()

    stopping = threading.Event()

    def ticker():
        while not stopping.wait(0.1):
            with out_lock:
                pass
            try:
                if bench.tick():
                    emit({'event': 'status', 'status': bench.status()})
            except Exception as exc:   # a device that fails while it is read
                emit({'event': 'error', 'error': str(exc)})

    threading.Thread(target=ticker, name='radio-tick', daemon=True).start()
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if not isinstance(request, dict):
            continue
        ident, op, values = request.get('id'), request.get('op'), request.get('values')
        values = values if isinstance(values, dict) else {}
        try:
            reply = {'id': ident, 'ok': True}
            if op == 'quit':
                bench.close('止めました')
                emit(reply)
                break
            if op == 'view':
                bench.view(request.get('open'), values)
            elif op == 'devices':
                bench.devices(values)
            elif op == 'setting':
                reply['audio'] = bench.setting(request.get('request') or {}, values)
            elif op == 'meter':
                bench.set_meter(request.get('on'), values)
            elif op == 'test':
                bench.test(request.get('request') or {}, values)
            elif op != 'status':
                raise ValueError('Invalid radio request')
            reply['status'] = bench.status(values)
            emit(reply)
        except Exception as exc:
            emit({'id': ident, 'ok': False, 'error': str(exc), 'status': bench.status(values)})
    stopping.set()
    bench.close('止めました')


if __name__ == '__main__':
    main()
