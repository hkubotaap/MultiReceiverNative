# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Launch a private Qt-free controller and its native receiver window."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import re
import shutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))


def activate_staged_ui(exe):
    pending = exe.parent / 'pending' / exe.name
    if pending.is_file():
        try:
            # Keep the staged build for a retry if another receiver still has
            # the executable open. Successful activation is atomic.
            temporary = exe.with_suffix('.update.exe')
            shutil.copyfile(pending, temporary)
            os.replace(temporary, exe)
            manifest = pending.with_name('build.json')
            if manifest.is_file():
                shutil.copyfile(manifest, exe.with_name('build.json'))
            pending.unlink()
        except PermissionError:
            pass


TITLE = 'MultiReceiver Native'
MB_YESNOCANCEL, MB_ICONQUESTION, MB_ICONERROR, MB_DEFBUTTON2, IDYES, IDNO = 0x3, 0x20, 0x10, 0x100, 6, 7
GRACEFUL_WAIT_SEC = 15


def message_box(text, flags):
    import ctypes
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags)


def describe_instances(holders):
    lines = []
    for holder in holders:
        started = time.strftime('%H:%M:%S', time.localtime(holder.root.created)) if holder.root.created else '不明'
        lines.append(f'・PID {holder.root.pid}（{started} 開始、{holder.detail}）')
    return '\n'.join(lines)


def stop_previous(holders):
    """Ask each earlier instance to shut down (its recordings are drained), then end what is left.

    Returns the holders that could not be stopped."""
    from core.pipeline import sdr_holders
    from core.ui.controller import shutdown_controller
    for holder in holders:
        for member in holder.members:
            found = re.search(r'--ready-file\s+("[^"]+"|\S+)', member.cmdline)
            if not found:
                continue
            try:
                session = json.loads(Path(found.group(1).strip('"')).read_text(encoding='utf-8'))
                shutdown_controller(session)
            except (OSError, ValueError, KeyError):
                pass
    deadline = time.monotonic() + GRACEFUL_WAIT_SEC
    remaining = list(holders)
    while remaining and time.monotonic() < deadline:
        time.sleep(.5)
        alive = {proc.pid: proc for proc in sdr_holders.list_processes()}
        remaining = [h for h in remaining if any(sdr_holders._same(alive.get(m.pid), m) for m in h.members)]
    return sdr_holders.stop_holders(remaining) if remaining else []


def resolve_previous_instances():
    """Yes replaces the previous instance; No starts another; Cancel aborts."""
    if os.name != 'nt':
        return True
    from core.pipeline.sdr_holders import find_native_instances
    holders = find_native_instances()
    if not holders:
        return True
    answer = message_box(
        f'{TITLE} は既に起動しています。\n\n{describe_instances(holders)}\n\n'
        '前のものを終了して、新しく起動しますか？\n'
        'はい：前のアプリを終了して起動\nいいえ：前のアプリを残して、もう1本起動\n'
        'キャンセル：今回の起動をやめる\n（前のアプリを終了する場合、受信中の録音は書き出してから終了します）',
        MB_YESNOCANCEL | MB_ICONQUESTION | MB_DEFBUTTON2)
    if answer == IDNO:
        return True
    if answer != IDYES:
        return False
    left = stop_previous(holders)
    if left:
        message_box('前のプロセスを終了できませんでした。\n\n' + describe_instances(left)
                    + '\n\nタスクマネージャーで終了してから、もう一度起動してください。', MB_ICONERROR)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mock', action='store_true')
    # The controller that owns the receiver stack: the Python one, or the C++ controller_native.exe (native_ui/controller).
    parser.add_argument('--controller', choices=('python', 'native'), default=os.environ.get('STD_T98_CONTROLLER', 'python'))
    args = parser.parse_args()
    if args.controller == 'native' and args.mock:
        raise RuntimeError('The native controller has no mock mode')
    if not resolve_previous_instances():
        return
    exe = ROOT / 'native_ui/bin/multireceiver_native.exe'
    activate_staged_ui(exe)
    activate_staged_ui(ROOT / 'native_ui/bin/controller_native.exe')
    activate_staged_ui(ROOT / 'native_ui/bin/radio_bench_native.exe')
    activate_staged_ui(ROOT / 'app/core/rf/chanbank/rf_backend.exe')
    if not exe.is_file():
        raise RuntimeError('Build native_ui first')
    library = Path(sys.executable).parent / 'Library/bin'
    env = dict(os.environ, PYTHONNOUSERSITE='1')
    if library.is_dir():
        env['PATH'] = str(library) + os.pathsep + env.get('PATH', '')
    folder = Path(tempfile.mkdtemp(prefix='t98-native-controller-')).resolve()
    ready = folder / 'ready.json'
    log = open(folder / 'controller.log', 'w', encoding='utf-8')
    if args.controller == 'native':
        controller_exe = Path(os.environ.get('STD_T98_CONTROLLER_EXE') or ROOT / 'native_ui/bin/controller_native.exe')
        if not controller_exe.is_file():
            raise RuntimeError(f'controller_native.exe was not found: {controller_exe}')
        command = [str(controller_exe), '--ready-file', str(ready), '--parent-pid', str(os.getpid()), '--app-root', str(ROOT / 'app')]
    else:
        command = [sys.executable, '-B', str(ROOT / 'app/tools/native_controller.py'), '--ready-file', str(ready), '--parent-pid', str(os.getpid())]
        if args.mock:
            command.append('--mock')
    controller = subprocess.Popen(command, cwd=ROOT / 'app', env=env, stdout=log, stderr=log,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    session = None
    try:
        deadline = time.monotonic()+20
        while not ready.exists():
            if controller.poll() is not None or time.monotonic()>deadline:
                raise RuntimeError(f'Controller failed to start. See {folder / "controller.log"}')
            time.sleep(.05)
        session = json.loads(ready.read_text(encoding='utf-8'))
        window = subprocess.Popen([str(exe), '--connect', f"127.0.0.1:{session['port']}", '--token', session['token']],
                                  cwd=ROOT, env=env)
        window.wait()
    finally:
        if session is None and controller.poll() is None:
            # No GUI was launched and no start request can have reached this owner.
            controller.terminate()
        if session and controller.poll() is None:
            from core.ui.controller import shutdown_controller
            try:
                shutdown_controller(session)
            except OSError:
                pass
        try:
            controller.wait(timeout=70)
        except subprocess.TimeoutExpired:
            # Keep the owner's recording drain alive; do not kill other stacks.
            pass
        log.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        if os.name == 'nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), 'MultiReceiver Native', 0x10)
        else:
            raise
