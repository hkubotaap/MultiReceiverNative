# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RecordingIndex with its maps in C (native_ui/src/index_maps_py.c) against the dict maps, operation by operation."""
import math
import random

import pytest

from core import native_settings
import recording_index
from recording_index import EDU_FIELDS, RecordingIndex

needs_maps = pytest.mark.skipif(recording_index._maps_library() is None, reason='Build the native UI first')


def same(a, b):
    """Equal with the same types, NaN equal to NaN, dicts in the same key order."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return a == b


class _Odd(int):
    pass


class _Summary(dict):
    pass


def value(rng):
    return rng.choice([None, True, False, 0, 1, -7, 511, 512, 2**63 - 1, 2**63, -2**70, 1.5, float('nan'), -0.0,
                       '', 'CSM', '受信', _Odd(3), [1, 2], (1,), {'k': 1}])


def summary(rng):
    """A summary as parse_summary makes it, as edu_summary_from makes it, or something odd."""
    from core.analysis.recording_quality import summarize_rows
    kind = rng.random()
    if kind < .45:
        rows = [{'F': 1, 'missed': rng.choice([0, 0, 1, None]), 'rich': {'parityOK': rng.random() < .9, 'M': rng.choice([1, 3, 0])},
                 'sacch': {'crcOK': rng.random() < .8, 'msgType': rng.choice([0, 1, 2]), 'callStat': rng.choice([0, 1]),
                           'userCode': rng.randrange(0, 600)}} for _ in range(rng.randrange(0, 6))]
        return summarize_rows(rows)
    if kind < .8:
        values = [value(rng) if rng.random() < .3 else rng.randrange(0, 50) for _ in EDU_FIELDS]
        values[0], values[1] = rng.randrange(0, 50), rng.randrange(0, 50)   # tot, okc: crc_pct is computed
        return recording_index.edu_summary_from(values)
    if kind < .9:
        return _Summary(uc=rng.randrange(0, 600), tot=1)
    return {f'k{i}': value(rng) for i in range(rng.choice([1, 5, 25]))}


def stamp(rng):
    return rng.choice([(rng.randrange(0, 3), rng.randrange(0, 3)), (1, 1), (1.0, 1), [1, 1], (True, 1), (1, 2**64)])


def run(index, rng, bases, steps):
    out = []
    for _ in range(steps):
        base = rng.choice(bases)
        op = rng.random()
        if op < .25:
            index.put_header(base, stamp(rng), rng.choice([(rng.choice([351_200_000, 351_212_500, 0]), value(rng),
                                                            rng.choice([True, False, None, 1])), (1, 2), (1, 2, 3, 4)]))
        elif op < .5:
            index.put_edu(base, stamp(rng), summary(rng))
        elif op < .6:
            index.put_analysis(base, (1, 2), (3, 4), {'complete': True, 'x': rng.random()})
        elif op < .7:
            out.append(('header', index.header(base, stamp(rng))))
        elif op < .8:
            out.append(('edu', index.edu_summary(base, stamp(rng))))
        elif op < .85:
            index.set_raw_files([f'D:/raw/{b}.t98raw' for b in bases if rng.random() < .8])
        elif op < .93:
            frequency, user_code, selected = (rng.choice([351_200_000, 351_212_500]), rng.randrange(0, 600),
                                              f'D:/raw/{rng.choice(bases)}.t98raw')
            try:   # odd header values raise in pool selection, both ways
                out.append(('pool', [(c.base, c.frequency, c.csm, c.summary) for c in
                                     index.pool_candidates(frequency, user_code, selected=selected, limit=8)]))
            except (IndexError, TypeError, AttributeError) as exc:
                out.append(('pool error', type(exc).__name__))
        else:   # an odd summary without the EDU fields makes the save raise KeyError, both ways
            keep = set(rng.sample(bases, len(bases) // 2)) if op < .96 else None
            try:
                out.append(('save', index.save(keep)))
            except KeyError as exc:
                out.append(('save error', str(exc)))
        out.append(('len', len(index._headers), len(index._edus), index._dirty))
    out.append(('headers', dict(index._headers.items())))
    out.append(('edus', dict(index._edus.items())))
    return out


@needs_maps
@pytest.mark.parametrize('seed', range(6))
def test_maps_in_c_behave_as_the_dicts(tmp_path, monkeypatch, seed):
    bases = [f'2026110{seed}_{i:04d}' for i in range(40)] + ['20261103_0001_ralcwi', '名前_0001']
    native = RecordingIndex(str(tmp_path / 'native.json'))
    assert native._maps is not None
    monkeypatch.setattr(recording_index, '_maps_library', lambda: None)
    reference = RecordingIndex(str(tmp_path / 'reference.json'))
    monkeypatch.undo()
    assert reference._maps is None
    got = run(native, random.Random(seed), bases, 1500)
    library = native_settings.library
    monkeypatch.setattr(native_settings, 'library', lambda: None)   # the reference writes with Python too
    expected = run(reference, random.Random(seed), bases, 1500)
    monkeypatch.setattr(native_settings, 'library', library)
    assert len(got) == len(expected)
    for step, (a, b) in enumerate(zip(got, expected)):
        assert same(a, b), (step, a, b)
    assert (tmp_path / 'native.json').read_bytes() == (tmp_path / 'reference.json').read_bytes()
    reloaded = RecordingIndex(str(tmp_path / 'native.json'))
    monkeypatch.setattr(recording_index, '_maps_library', lambda: None)
    reread = RecordingIndex(str(tmp_path / 'native.json'))
    monkeypatch.undo()
    for name in ('_headers', '_edus', '_analysis', '_dirty'):
        mine = getattr(reloaded, name)
        assert same(dict(mine.items()) if type(mine) is recording_index._TableView else mine, getattr(reread, name)), name
