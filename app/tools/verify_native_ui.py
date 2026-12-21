# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Verify/benchmark only the isolated replay GUI. Never opens RF/audio ports."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    exe = ROOT / 'native_ui/bin/multireceiver_native.exe'
    native = []
    env = dict(os.environ)
    library = Path(sys.executable).parent / 'Library/bin'
    if library.is_dir():
        env['PATH'] = str(library) + os.pathsep + env.get('PATH', '')
    cases = [('self_test', ['--self-test-ui', '--scale', '1'])]
    for name, scale in [('scale1', 1), ('scale15', 1.5), ('scale2', 2)]:
        cases.append((name, ['--benchmark', '--scale', str(scale), '--width', str(round(1500*scale)), '--height', str(round(940*scale))]))
    cases.append(('warp', ['--benchmark', '--software', '--scale', '1']))
    for name, extra in cases:
        report = out / (name + '.json')
        subprocess.run([str(exe), *extra, '--frames', '180', '--report', str(report), '--capture', str(out / (name + '.bmp'))],
                       cwd=out, env=env, check=True, timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        data = json.loads(report.read_text(encoding='utf-8'))
        assert data['rf_connected'] is False and data['card_textures'] <= 5
        if name == 'self_test':
            assert data['japanese_input_test'] and data['resize_count'] >= 2
        data['case'] = name
        native.append(data)
        print(name, round(data['cpu_frame_median_ms'], 3), 'ms CPU;', round(data['gpu_frame_median_ms'], 3), 'ms GPU', flush=True)
    result = dict(executable_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(), native=native,
                  scope='Sampled UI replay only. No RF/audio or presentation/vsync.',
                  real_ime_composition='manual verification pending')
    (out / 'summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
