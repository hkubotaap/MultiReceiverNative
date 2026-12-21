# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Validate portable vocoder paths and optionally run CPU inference, without SDR/audio."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quick', action='store_true', help='Check paths and hashes without starting inference')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    # Validate the installation itself, independently of development overrides.
    for key in list(os.environ):
        if key.startswith(('AMBE_AI_', 'RALCWI_AI_', 'NCD_LUT_', 'DCR_NEURAL_', 'DCR_NCD_')):
            os.environ.pop(key, None)
    from core.analysis import neural_vocoder as ambe, ncd_lut, ncd_lut_v3, ncd_stream
    from core.audio import neural_ralcwi as ralcwi
    from core.audio.ralcwi_codec import require
    from vendor.ambe2 import bitio
    import numpy as np
    expected_root = ROOT / 'vocoders'
    for project in (ambe.project_root(), ralcwi.project_root()):
        if not project.is_relative_to(expected_root):
            raise RuntimeError(f'External development path is still in use: {project}')
    bundled_python = ROOT / 'python/python.exe'
    assert Path(ambe.python_command()[0]).resolve() == bundled_python.resolve()
    assert Path(ralcwi.python_command()[0]).resolve() == bundled_python.resolve()
    manifest = json.loads((expected_root / 'manifest.json').read_text(encoding='utf-8'))
    for relative, expected in manifest['files'].items():
        path = (expected_root / relative).resolve()
        assert path.is_relative_to(expected_root) and path.is_file(), relative
        with path.open('rb') as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == expected['sha256'], relative
    report = {'portable_paths': True, 'verified_files': len(manifest['files']), 'inference': {}}
    if not args.quick:
        frames = [bytes(bitio.bytes_to_bits(bitio.u_to_info49(bitio.b_to_u((10 + i, 3, 12, 42, 5, 2, 1, 2, 3))), 49))
                  for i in range(8)]
        for name, factory in (
            ('ambe_ai', lambda: ambe.Worker(command=[str(bundled_python)], worker_args=('--device', 'cpu'))),
            ('ncd-lut-v2', ncd_lut.Worker), ('ncd-lut-v3', ncd_lut_v3.Worker),
            ('ncd-stream-cpu', lambda: ncd_stream.Worker(command=[str(bundled_python)], device='cpu')),
        ):
            worker = factory()
            try:
                worker.request_timeout = 20
                worker.reset()
                output = worker.decode_many(frames)
                assert len(output) == len(frames)
                assert all(values.shape == (160,) and np.isfinite(values).all() and kind != 3 for values, kind in output)
                worker.reset()
                single, kind = worker.decode(frames[0])
                assert single.shape == (160,) and np.isfinite(single).all() and kind != 3
                report['inference'][name] = {'frames': len(output), 'device': worker.info.get('device_type', 'cpu')}
            finally:
                worker.close()
        payload = require().load_model().quiet_payload.hex()
        for name, arguments in (
            ('ralcwi_ai', None),
        ):
            worker = ralcwi.Worker(command=[str(bundled_python)], arguments=arguments)
            try:
                worker.request({'op': 'open', 'session_id': 'verify'})
                response = worker.request({'op': 'feed', 'session_id': 'verify', 'payload_hex': payload})
                pcm = base64.b64decode(response['pcm_s16le_b64'])
                assert response['sample_rate'] == 8000 and response['samples'] == 640 and len(pcm) == 1280
                worker.request({'op': 'close', 'session_id': 'verify'})
                report['inference'][name] = {'samples': 640, 'rate': 8000}
            finally:
                worker.close()
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
