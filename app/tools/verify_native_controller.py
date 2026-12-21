# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Exercise native start/gain/squelch/stop against a private mock controller."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONNOUSERSITE='1')
    library = Path(sys.executable).parent / 'Library/bin'
    if library.is_dir():
        env['PATH'] = str(library)+os.pathsep+env.get('PATH', '')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    from core.ui.controller import shutdown_controller
    with tempfile.TemporaryDirectory(prefix='t98-controller-test-') as folder:
        ready = Path(folder)/'ready.json'
        with open(args.out/'controller.log', 'w', encoding='utf-8') as log:
            process = subprocess.Popen([sys.executable, '-B', str(ROOT/'app/tools/native_controller.py'), '--mock', '--ready-file', str(ready), '--parent-pid', str(os.getpid())],
                                       cwd=ROOT, env=env, stdout=log, stderr=log, creationflags=flags)
            session = None
            try:
                deadline = time.monotonic()+20
                while not ready.exists():
                    if process.poll() is not None or time.monotonic()>deadline:
                        raise RuntimeError('Mock controller startup failed; see controller.log')
                    time.sleep(.05)
                session = json.loads(ready.read_text(encoding='utf-8'))
                command = [str(ROOT/'native_ui/bin/multireceiver_native.exe'), '--connect', f"127.0.0.1:{session['port']}", '--token', session['token'],
                           '--self-test-controller', '--frames', '240', '--report', str(args.out/'native.json'), '--capture', str(args.out/'native.bmp')]
                result = subprocess.run(command, cwd=ROOT, env=env, creationflags=flags, timeout=30, capture_output=True)
                if result.returncode:
                    raise RuntimeError('Native controller test failed; see native_ui_error.log')
                report = json.loads((args.out/'native.json').read_text())
                assert report['controller_self_test'] is True and report['controller_snapshots'] >= 3 and report['rf_connected'] is False
                print(json.dumps(dict(passed=True, snapshots=report['controller_snapshots'], channels=report['channels'])))
            finally:
                if session and process.poll() is None:
                    shutdown_controller(session)
                # Only a mock process owned by this test can be terminated on failure.
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate();process.wait(timeout=5)


if __name__ == '__main__':
    main()
