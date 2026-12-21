# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native EDU root inventory versus independent prior scandir behavior."""
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
import recording_index as module
from recording_scan import DirScanCache


def day(base):
    return base[:4] + '-' + base[4:6] + '-' + base[6:8]


def test_top_inventory_exact_and_no_python_scandir():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for i in range(300):
            (root / (f'20261203_{i:06d}_' + '\u53d7\u4fe1\U0001f600.jsonl')).write_bytes(b'x' * (i % 17))
        for name in ('2026-12-02', '2026-12-03', 'other.jsonl'):
            (root / name).mkdir()
        (root / 'ignored.JSONL').write_bytes(b'ignored')
        (root / 'ignored.txt').write_bytes(b'ignored')
        with patch.object(module, 'native_directory', lambda *args: None):
            expected = module._edu_top(root)
        with patch.object(module.os, 'scandir', side_effect=AssertionError('Python root scan')):
            actual = module._edu_top(root)
        assert actual == expected
        assert module._edu_top(root / 'missing') == ({}, [])


def test_day_priority_partial_refresh_and_growing_recording():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name in ('2026-12-02', '2026-12-03', 'unrelated'):
            (root / name).mkdir()
        bases = ['20261202_010000_call', '20261203_010000_call']
        for base in bases:
            (root / (base + '.jsonl')).write_bytes(b'flat')
            (root / day(base) / (base + '.jsonl')).write_bytes(b'day')
        # A file in the wrong day must never override the flat copy.
        misplaced = '20261204_010000_call'
        (root / (misplaced + '.jsonl')).write_bytes(b'fallback')
        (root / '2026-12-03' / (misplaced + '.jsonl')).write_bytes(b'wrong')
        (root / 'unrelated' / (bases[0] + '.jsonl')).write_bytes(b'wrong')
        native = module.RecordingIndex(str(root / 'native-index'))
        reference = module.RecordingIndex(str(root / 'reference-index'))
        native_cache, reference_cache = DirScanCache(), DirScanCache()
        def compare(folders=None):
            native.scan_edu(str(root), day, folders, native_cache)
            with patch.object(module, 'native_directory', lambda *args: None):
                reference.scan_edu(str(root), day, folders, reference_cache)
            assert native._edu_parts == reference._edu_parts
            assert native._edu_complete == reference._edu_complete
            for base in bases + [misplaced, '20261205_missing']:
                assert native.edu_file(base) == reference.edu_file(base)
        compare()
        assert native.edu_file(bases[0])[0] == str(root / day(bases[0]) / (bases[0] + '.jsonl'))
        assert native.edu_file(misplaced)[0] == str(root / (misplaced + '.jsonl'))
        kept = native._edu_parts['2026-12-02']
        live = root / '2026-12-03' / (bases[1] + '.jsonl')
        with live.open('ab') as f:
            f.write(b'growing')
        assert native.edu_file(bases[1])[1][0] == len(b'daygrowing')
        compare({'2026-12-03'})
        assert native._edu_parts['2026-12-02'] is kept
        live.unlink()
        compare({'2026-12-03'})
        assert native.edu_file(bases[1])[0] == str(root / (bases[1] + '.jsonl'))
        # First partial inventory must still look up an unscanned day directly.
        fresh = module.RecordingIndex(str(root / 'fresh-index'))
        fresh.scan_edu(str(root), day, {'2026-12-03'})
        assert fresh.edu_file(bases[0]) == native.edu_file(bases[0])


def test_partial_root_error_discards_rows():
    with patch.object(module, 'native_directory', lambda *args: ([('x.jsonl', 1, 2, False)], 5)):
        assert module._edu_top('unused') == ({}, [])


if __name__ == '__main__':
    test_top_inventory_exact_and_no_python_scandir()
    test_day_priority_partial_refresh_and_growing_recording()
    test_partial_root_error_discards_rows()
    print('EDU inventory, partial refresh, day precedence and live growth: passed')
