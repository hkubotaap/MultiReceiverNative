# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Package 4 in C (native_ui/src/key_store.c, settings_store.c via core.native_settings) against the Python
reference each module keeps."""
import json
import math
import random
import struct

import pytest

from core import native_settings
from core.crypto import secret_key

native = native_settings.library()
needs_native = pytest.mark.skipif(native is None, reason='Build the native UI first (app/tools/build_native_ui.py)')


def outcome(function, *args, **kwargs):
    try:
        return 'ok', function(*args, **kwargs)
    except ValueError as exc:
        return 'ValueError', str(exc)


def test_the_module_uses_the_library_when_it_is_installed():
    if native is None:
        assert secret_key.parse_secret_key is secret_key.REFERENCE['parse_secret_key']
    else:
        assert all(getattr(secret_key, name) is getattr(native, name) for name in secret_key.REFERENCE)


@needs_native
def test_every_key_formats_splits_and_validates_as_the_reference():
    ref = secret_key.REFERENCE
    for key in list(range(-3, secret_key.MAX_SECRET_KEY + 40)) + [2 ** 31, 2 ** 63, 2 ** 64 + 5, -2 ** 70]:
        for name in ('split_secret_key', 'format_secret_key', 'valid_secret_key'):
            assert outcome(getattr(native, name), key) == outcome(ref[name], key), (name, key)
        if key <= secret_key.MAX_SECRET_KEY and key >= 0:
            text = ref['format_secret_key'](key) if ref['valid_secret_key'](key) else str(key)
            for packed in (False, True):
                assert outcome(native.parse_secret_key, text, allow_packed=packed) == \
                    outcome(ref['parse_secret_key'], text, allow_packed=packed), (text, packed)


class Number(int):
    pass


@needs_native
def test_text_and_odd_values_parse_as_the_reference():
    rng = random.Random(20261203)
    pieces = ['0', '1', '9', '10', '15', '16', '00365', '32767', '32768', '99999999999999999999', '-', ' ', '\t',
              '　', ' ', ' ', '​', '１', '٣', '+', 'a', '\ud800', '\x00', '\n', '1e3', '.']
    values = ['', ' ', '10-12345', ' 10-12345 ', '　 3-1 ', '1-2-3', '0-0', '15-32767', '16-1', '1--2',
              True, False, None, 1.0, 12.5, b'12', [12], Number(12345), Number(10 << 15), 2 ** 80, -1]
    for _ in range(30000):
        values.append(''.join(rng.choice(pieces) for _ in range(rng.randrange(0, 6))))
    for value in values:
        for packed in (False, True, 1, 0, 'x', ''):
            got = outcome(native.parse_secret_key, value, allow_packed=packed)
            want = outcome(secret_key.REFERENCE['parse_secret_key'], value, allow_packed=packed)
            assert got == want, (value, packed)
            if got[0] == 'ok' and isinstance(value, int):
                assert got[1] is value   # an int comes back as the same object, as before
    for series, code in [(0, 0), (0, 5), (15, 32767), (16, 1), (-1, 1), (1, 32768), (True, 1), (1, False), (1.0, 2),
                         ('1', 2), (Number(3), Number(4)), (2 ** 70, 1)]:
        assert outcome(native.pack_secret_key, series, code) == outcome(secret_key.REFERENCE['pack_secret_key'], series, code)
    with pytest.raises(TypeError):
        native.parse_secret_key('1', True)   # allow_packed stays keyword-only


# ---- settings JSON ---------------------------------------------------------------------------------------
def same(a, b):
    """Equal with the same types all the way down (1, 1.0 and True differ; NaN equals NaN)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return a == b


def random_float(rng):
    kind = rng.randrange(6)
    if kind == 0:
        return struct.unpack('<d', rng.getrandbits(64).to_bytes(8, 'little'))[0]   # any bit pattern
    if kind == 1:
        return rng.choice([0.0, -0.0, 1.0, -1.5, 0.1, 1e16, 1e15, 9999999999999998.0, 1e-4, 1e-5, 123.456, 5e-324,
                           1.7976931348623157e308, 2.5, 100.0, math.inf, -math.inf, math.nan])
    return round(rng.uniform(-1e6, 1e6), rng.randrange(0, 10)) * 10 ** rng.randrange(-30, 30)


def random_text(rng):
    pieces = ['a', 'Z', ' ', '"', '\\', '/', '\n', '\r', '\t', '\b', '\f', '\x00', '\x1f', '\x7f', 'é', '音量',
              ' ', '\U0001f600', '﻿', 'true', '1']
    return ''.join(rng.choice(pieces) for _ in range(rng.randrange(0, 8)))


def random_value(rng, depth=0):
    kind = rng.randrange(10 if depth < 4 else 7)
    if kind == 0:
        return None
    if kind == 1:
        return rng.random() < .5
    if kind == 2:
        return rng.choice([0, -1, 1, 469_000_000, 2 ** 63, -2 ** 64, 10 ** 40, rng.randrange(-10 ** 6, 10 ** 6)])
    if kind in (3, 4):
        return random_float(rng)
    if kind in (5, 6):
        return random_text(rng)
    if kind == 7:
        return [random_value(rng, depth + 1) for _ in range(rng.randrange(0, 5))]
    if kind == 8:
        return tuple(random_value(rng, depth + 1) for _ in range(rng.randrange(0, 3)))
    return {random_text(rng): random_value(rng, depth + 1) for _ in range(rng.randrange(0, 6))}


@needs_native
def test_settings_json_writes_the_bytes_json_dumps_writes():
    rng = random.Random(4)
    styles = [(None, False, False), (1, True, True), (1, True, False), (2, False, False)]
    for _ in range(4000):
        value = random_value(rng)
        if rng.random() < .7:
            value = {random_text(rng): random_value(rng) for _ in range(rng.randrange(1, 8))}
        for indent, sort_keys, crlf in styles:
            text = json.dumps(value, ensure_ascii=False, indent=indent, sort_keys=sort_keys)
            want = (text.replace('\n', '\r\n') if crlf else text).encode('utf-8')
            assert native.dumps_settings(value, indent, sort_keys, crlf) == want, (value, indent, sort_keys)
    assert native.dumps_settings({'a': 10 ** 4299}, None, False, False) == json.dumps({'a': 10 ** 4299}).encode()
    assert native.dumps_settings({'a': 10 ** 4300}, None, False, False) is NotImplemented   # json.dumps raises
    # What json.dumps does differently or refuses is left to it.
    class Text(str):
        pass
    for odd in ({'a': {1}}, {1: 'x'}, {'a': Text('x')}, {'\ud800': 1}, {'a': '\udc00'}, [object()], 2 ** 70 + 0.5j):
        assert native.dumps_settings(odd, None, False, False) is NotImplemented
    deep = []
    for _ in range(500):
        deep = [deep]
    assert native.dumps_settings(deep, None, False, False) is NotImplemented


@needs_native
def test_settings_json_reads_what_json_loads_reads_and_leaves_the_rest_to_it():
    rng = random.Random(5)
    documents = [b'', b' ', b'{}', b'[]', b'{"a":1,}', b'[1,]', b'{"a" 1}', b'01', b'-0', b'-', b'1.', b'1e', b'1e+',
                 b'.5', b'NaN', b'-Infinity', b'Infinity', b'nan', b'\xef\xbb\xbf{}', b'"\\ud800"', b'"\\ud83d\\ude00"',
                 b'"\\uD83D\\uDE00"', b'"\\u12"', b'"\\x41"', b'"a\nb"', b'"\xed\xa0\x80"', b'"\xc0\xaf"', b'"\xf4\x90\x80\x80"',
                 b'{"a":1,"a":2}', b'{"a":1, "b":{"a":1}}', b' \t\r\n{"k" : [ 1 , 2.5e-3 , true , null ] } \r\n',
                 b'1' * 4300, b'1' * 4301, b'-' + b'1' * 4300, b'[' * 450 + b']' * 450, b'"\x7f"', b'1 2', b'{"a":"b"}x']
    for _ in range(3000):
        value = random_value(rng)
        text = json.dumps(value, ensure_ascii=rng.random() < .3, indent=rng.choice([None, 1, 2]),
                          sort_keys=rng.random() < .5)
        data = text.encode('utf-8')
        documents.append(data)
        if data:
            broken = bytearray(data)
            broken[rng.randrange(len(broken))] = rng.randrange(256)
            documents.append(bytes(broken))
    native_reads = 0
    for data in documents:
        got = native.loads_settings(data)
        try:
            want = json.loads(data.decode('utf-8'))
        except (ValueError, RecursionError):
            assert got is NotImplemented, data[:80]
            continue
        if got is not NotImplemented:
            native_reads += 1
            assert same(got, want), data[:80]
    assert native_reads > 2500   # the C reader handles the ordinary files itself


# ---- recording key cache ---------------------------------------------------------------------------------
@needs_native
def test_key_cache_matches_the_reference_step_by_step(tmp_path):
    from core.secret.recording_keys import RecordingKeyCache, ReferenceRecordingKeyCache
    rng = random.Random(6)
    roots = [tmp_path / 'native', tmp_path / 'reference']
    for root in roots:
        (root / 'day').mkdir(parents=True)
    names = ['day/a.t98raw', 'day/B.t98raw', 'c.t98raw']
    caches = None

    def files(root):
        return [root / name for name in names], root / 'day' / 'a.jsonl'

    def write_both(index, size):
        for root in roots:
            raws, _edu = files(root)
            raws[index].write_bytes(bytes(size))
        mtime = 1_700_000_000_000_000_000 + rng.randrange(10 ** 9)
        for root in roots:   # the same mtime in both trees, so the stamps compare alike
            os.utime(files(root)[0][index], ns=(mtime, mtime))

    import os
    for index in range(len(names)):
        write_both(index, 100 + index)
    for root in roots:
        files(root)[1].write_text('edu')
    edu_time = 1_700_000_000_000_000_000
    for root in roots:
        os.utime(files(root)[1], ns=(edu_time, edu_time))

    def stamp_of(path):
        info = path.stat()
        return info.st_size, info.st_mtime_ns

    from collections import Counter
    outcomes = Counter()
    for step in range(1500):
        if caches is None or rng.random() < .03:   # (re)open: the records come back from the file
            caches = [RecordingKeyCache(roots[0] / 'recording_keys.json'),
                      ReferenceRecordingKeyCache(roots[1] / 'recording_keys.json')]
        action = rng.random()
        if action < .05:
            write_both(rng.randrange(len(names)), rng.randrange(90, 120))
            continue
        index = rng.randrange(len(names))
        # Mostly the values a real call uses, so lookups hit often; odd values otherwise.
        typical = rng.random() < .75
        frequency = 351_050_000 if typical else rng.choice([351_056_250, 0, -5, True, 351_050_000.0, '351050000', None])
        user_code = 12 if typical else rng.choice([0, 511, 512, None, True, -1, 12.0])
        key = rng.choice([301, '301', ' 301 ']) if typical else rng.choice([328045, '10-00365', 0, '16-1', 'x', -3, 10 << 15, True])
        with_context = rng.random() < (.2 if typical else .5)
        current, as_list = rng.random() < .9, rng.random() < .5
        binding, with_metadata = (0 if typical else rng.choice([0, 301])), rng.random() < .9
        results = []
        for root, cache in zip(roots, caches):   # the same choices in both trees
            raws, edu = files(root)
            stamp = stamp_of(raws[index])
            stamp = (list(stamp) if as_list else stamp) if current else (stamp[0], stamp[1] + 1)
            context = dict(analysis=2, edu=list(stamp_of(edu)), binding=binding) if with_context else None
            metadata = edu if with_context and with_metadata else None
            if action < .5:
                results.append(cache.remember(raws[index], frequency, user_code, key, stamp, context=context,
                                              metadata_path=metadata))
            else:
                results.append(cache.lookup(raws[index], frequency, user_code, stamp, context=context,
                                            metadata_path=metadata))
        assert results[0] == results[1], (step, action, frequency, user_code, key)
        outcomes[('remember' if action < .5 else 'lookup', bool(results[0]))] += 1
        texts = [(root / 'recording_keys.json').read_bytes() if (root / 'recording_keys.json').exists() else None
                 for root in roots]
        assert texts[0] == texts[1], step
    assert b'"records"' in texts[0]
    # Both outcomes of both operations occurred, so agreement is not just agreeing failures.
    assert min(outcomes[(op, hit)] for op in ('remember', 'lookup') for hit in (True, False)) >= 20, outcomes


# ---- settings files --------------------------------------------------------------------------------------
@needs_native
def test_settings_files_write_the_same_bytes_as_the_reference(tmp_path, monkeypatch):
    from core.ui.audio_settings import AudioSettingsFile
    from core.ui.controller import Preferences
    values = [('volume', 0.75), ('profile_path', ''), ('名前', '値 "引用"\n'), ('gain', 40.4), ('flag', True)]

    def run(folder):
        folder.mkdir()
        prefs = Preferences(path=folder / 'settings.json')
        for name, value in values:
            prefs.set(name, value)
        audio = AudioSettingsFile(tmp_path, Preferences(memory=True), path=folder / 'audio_settings.json')
        audio.update(volume=0.5, frequencies=[351_050_000, 351_056_250], note='音声\t設定', ratio=1e-7)
        audio.update(remove=('ratio',), voice_output=False)
        return [(folder / name).read_bytes() for name in ('settings.json', 'audio_settings.json')]

    native_bytes = run(tmp_path / 'native')
    monkeypatch.setattr(native_settings, 'library', lambda: None)
    reference_bytes = run(tmp_path / 'reference')
    assert native_bytes == reference_bytes
    assert native_bytes[0].count(b'\r\n') > 3 and b'\r\n' not in native_bytes[1]
    assert list(tmp_path.rglob('*.tmp')) == []


# ---- profile TOML ----------------------------------------------------------------------------------------
def random_toml(rng):
    pieces = ['[sdr]', '[demod]', ' [sdr] ', '[sdr.sub]', '# comment', 'freq_err_offset = 10', 'freq_err_offset=3',
              '  freq_err_offset  =  -2 # x', 'tuner_gain = 40.4', 'agc = true', 'name = "x = y"', 'bare', '',
              '   ', '　[demod]　', 'squelch_threshold = -40', '#freq_err_offset = 9', '[', '値 = "音"']
    breaks = ['\n', '\n', '\r\n', '\r', ' ', '\x0c', '\x85']
    lines = [rng.choice(pieces) for _ in range(rng.randrange(0, 10))]
    return ''.join(line + rng.choice(breaks) for line in lines) + (rng.choice(pieces) if rng.random() < .3 else '')


@needs_native
def test_profile_toml_edits_match_the_reference(tmp_path):
    from app import profile_store
    rng = random.Random(7)
    keys = [('sdr', 'freq_err_offset'), ('demod', 'squelch_threshold'), ('sdr', 'agc'), ('sdr', 'device_args'),
            ('new', 'key'), ('sdr', '')]
    values = [None, 0, -340, 1030.0, 40.4, True, False, 'serial=0001', "it's", '音声', 1e300, float('nan')]
    for case in range(3000):
        text = random_toml(rng)
        edits = [(*rng.choice(keys), rng.choice(values)) for _ in range(rng.randrange(1, 4))]
        want = text
        for section, key, value in edits:
            want = profile_store._reference_set_toml_scalar(want, section, key, value)
        got = text
        for section, key, value in edits:
            got = profile_store.set_toml_scalar(got, section, key, value)
        assert got == want, (text, edits)
        if case % 10 == 0:   # the same edits through the files, native and reference
            native_path, reference_path = tmp_path / f'n{case}.toml', tmp_path / f'r{case}.toml'
            for path in (native_path, reference_path):
                path.write_text(text, encoding='utf-8', newline='')
            profile_store._edit_profile(native_path, edits)
            library = native_settings.library
            try:
                native_settings.library = lambda: None
                profile_store._edit_profile(reference_path, edits)
            finally:
                native_settings.library = library
            assert native_path.read_bytes() == reference_path.read_bytes(), (text, edits)
    bad = tmp_path / 'latin1.toml'
    bad.write_bytes(b'[sdr]\nname = "\xe9"\n')
    with pytest.raises(UnicodeDecodeError):
        profile_store.write_freq_err_offset(bad, 5)
    with pytest.raises(FileNotFoundError):
        profile_store.write_freq_err_offset(tmp_path / 'missing.toml', 5)


# ---- recording index -------------------------------------------------------------------------------------
def random_index_document(rng, fields_v3, fields_v4, fields):
    def value():
        return rng.choice([0, 1, 7, 12, -3, 2.5, 0.0, True, False, None, 'CSM', '', 351_200_000, float('nan')])

    def row(length):
        return [rng.randrange(10 ** 6), 1_700_000_000_000_000_000 + rng.randrange(10 ** 9)] + [value() for _ in range(length)]

    clean = rng.random() < .5   # half the documents hold only the shapes a real index has
    records = {}
    for i in range(rng.randrange(0, 40)):
        base = rng.choice(['20261012', '20261028', '20261029', '20261103', '2026', 'x受信']) + f'_{i:04d}' + \
            rng.choice(['', '_ch03', '_ralcwi'])
        if not clean and rng.random() < .03:
            records[base] = rng.choice([[], 'odd', 5, None])
            continue
        entry = {}
        if rng.random() < .8:
            entry['r'] = rng.choice([row(3), row(3), row(4), [], None] + ([] if clean else [row(1), 'abc']))
        if rng.random() < .8:
            n = rng.choice([len(fields_v3)] * 3 + [len(fields_v4)] * 3 + [len(fields)] * 3 + ([] if clean else [5, 0]))
            e = row(n)
            if clean and n:   # tot / okc are counts in a real summary
                e[2], e[3] = rng.randrange(0, 500), rng.randrange(0, 500)
            if n and rng.random() < .3:
                e[2] = rng.choice([0, 0.0, 10, 2.5, float('nan')] + ([] if clean else [True, None]))   # tot
            entry['e'] = e if clean or rng.random() < .97 else rng.choice([[], None, 'e'])
        if rng.random() < .3:
            entry['a'] = rng.choice([[[1, 2], [3, 4], {'complete': True, 'model_blocks': 2}, 1],
                                     [[1, 2], [3, 4], {}, 1.0], [[1], [2], {}, True], [1, 2, [], 1], [1, 2, {}, 2], [1]])
        records[base] = entry
    version = rng.choice([1, 2, 3, 4, 5, 5, 5, 6, None] + ([] if clean else [True, 4.0, '5']))
    document = {'records': records} if clean or rng.random() < .97 else {'records': rng.choice([[], 'x'])}
    if version is not None:
        document['version'] = version
    return document if clean or rng.random() < .98 else rng.choice([[], 'x', 5])


def strictly_equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(strictly_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return list(a) == list(b) and all(strictly_equal(a[k], b[k]) for k in a)
    return a == b


@needs_native
def test_recording_index_loads_and_saves_as_the_reference(tmp_path, monkeypatch):
    import recording_index
    from recording_index import EDU_FIELDS, EDU_FIELDS_V3, EDU_FIELDS_V4, RecordingIndex
    rng = random.Random(8)
    library = native_settings.library
    native_loads = 0
    for case in range(1500):
        document = random_index_document(rng, EDU_FIELDS_V3, EDU_FIELDS_V4, EDU_FIELDS)
        path = tmp_path / f'index{case}.json'
        path.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
        native = RecordingIndex(str(path))
        reference = RecordingIndex.__new__(RecordingIndex)
        monkeypatch.setattr(native_settings, 'library', lambda: None)
        reference.__init__(str(path))
        monkeypatch.setattr(native_settings, 'library', library)
        for name in ('_headers', '_edus', '_analysis', '_dirty'):
            got = getattr(native, name)
            if type(got) is recording_index._TableView:   # the C maps: what they hold, in their order
                got = dict(got.items())
            assert strictly_equal(got, getattr(reference, name)), (case, name, document)
        if native_settings.library().load_recording_index(str(path), EDU_FIELDS, len(EDU_FIELDS_V3),
                                                          len(EDU_FIELDS_V4), 5, '20261029') is not NotImplemented:
            native_loads += 1
        # Saving the loaded maps (plus a few updates) writes the same bytes both ways.
        for index in (native, reference):
            index.put_header('新しい_0001', (1, 2), (351_200_000, 'C', None))
            index.put_analysis('20261103_0001', (1, 2), (3, 4), {'complete': True, 'x': 1.5})
        native.save()
        monkeypatch.setattr(native_settings, 'library', lambda: None)
        reference.path = str(tmp_path / f'reference{case}.json')
        reference.save()
        monkeypatch.setattr(native_settings, 'library', library)
        assert path.read_bytes() == (tmp_path / f'reference{case}.json').read_bytes(), case
    assert native_loads > 600   # most documents are read in C, not handed back


@needs_native
def test_recording_index_works_with_an_older_library(tmp_path, monkeypatch):
    """A distribution whose settings library predates the index functions keeps the previous path."""
    import recording_index
    library = native_settings.library()

    class Older:
        def __getattr__(self, name):
            if name in ('load_recording_index', 'encode_recording_index'):
                raise AttributeError(name)
            return getattr(library, name)

    path = tmp_path / 'index.json'
    first = recording_index.RecordingIndex(str(path))
    first.put_header('20261103_0001', (1, 2), (351_200_000, 'C', True))
    assert first.save()
    monkeypatch.setattr(native_settings, 'library', lambda: Older())
    older = recording_index.RecordingIndex(str(path))
    assert older.header('20261103_0001', (1, 2)) == (351_200_000, 'C', True)
    older.put_header('20261103_0002', (3, 4), (351_206_250, '', False))
    assert older.save()
    monkeypatch.setattr(native_settings, 'library', lambda: library)
    assert set(recording_index.RecordingIndex(str(path))._headers) == {'20261103_0001', '20261103_0002'}


# ---- recording folder inventories --------------------------------------------------------------------------
def build_recording_tree(root, rng):
    names = ['20261103_120000_000001_ch03', '20261103_120001_000002', '20261104_000000_x', '2026110_short',
             'notes', '受信_20261103', '２０２６１１０３_full', '20261103_受信', '20261103']
    for kind in ('raw', 'edu'):
        for day in ('2026-11-03', '2026-11-04', 'misc', '2026-11-05'):
            folder = root / kind / day
            folder.mkdir(parents=True)
            for _ in range(rng.randrange(0, 30)):
                name = rng.choice(names) + f'_{rng.randrange(10 ** 6)}'
                ext = rng.choice(['.t98raw', '.jsonl'] * 4 + ['.T98RAW', '.jsonl.tmp', '.wav', ''])
                (folder / (name + ext)).write_bytes(bytes(rng.randrange(0, 50)))
            if rng.random() < .3:
                (folder / 'nested').mkdir()
                (folder / 'nested' / '20261103_9.t98raw').write_bytes(b'x')
        for name in rng.sample(names, 4):   # the old flat layout
            (root / kind / (name + ('.t98raw' if kind == 'raw' else '.jsonl'))).write_bytes(b'flat')


@needs_native
def test_folder_inventories_match_the_previous_paths(tmp_path, monkeypatch):
    import recording_index
    import recording_scan
    from core.audio import recording_scan_native
    rng = random.Random(9)
    library = native_settings.library
    for case in range(12):
        root = tmp_path / f'case{case}'
        build_recording_tree(root, rng)
        snapshots = []
        calls = {}
        real = library()

        class Counting:   # the C run must really go through the C builders
            def __getattr__(self, name):
                function = getattr(real, name)
                if not callable(function):
                    return function

                def counted(*args):
                    calls[name] = calls.get(name, 0) + 1
                    return function(*args)
                return counted
        for mode in ('c', 'previous native', 'scandir'):
            if mode == 'c':
                monkeypatch.setattr(native_settings, 'library', lambda: Counting())
            else:
                monkeypatch.setattr(native_settings, 'library', lambda: None)
            if mode == 'scandir':
                monkeypatch.setattr(recording_scan_native, 'directory', lambda path, ext: None)
                monkeypatch.setattr(recording_scan, 'native_directory', lambda path, ext: None)
                monkeypatch.setattr(recording_index, 'native_directory', lambda path, ext: None)
            cache = recording_scan.DirScanCache()
            tree = sorted(cache.scan_tree(str(root / 'raw'), '.t98raw'))
            flat = sorted(recording_scan.files_in_dir(str(root / 'raw' / '2026-11-03'), '.t98raw'))
            index = recording_index.RecordingIndex(str(root / f'index-{mode}.json'))
            index.scan_edu(str(root / 'edu'), recording_scan.day_folder, None, cache)
            parts = {name: dict(sorted(part.items())) for name, part in index._edu_parts.items()}
            index.scan_edu(str(root / 'edu'), recording_scan.day_folder, {'2026-11-04'}, None)
            partial = {name: dict(sorted(part.items())) for name, part in index._edu_parts.items()}
            index.set_raw_files([path for path, _size, _mtime in tree] + [r'C:\x\.hidden', 'a.b.c', 'plain', 'd/e.f'])
            snapshots.append((tree, flat, parts, partial, index._raw_files))
            monkeypatch.undo()
        assert snapshots[0] == snapshots[1] == snapshots[2], case
        assert all(calls.get(name) for name in ('scan_directory', 'joined_files', 'edu_flat')), calls
        # the EDU day maps and the RAW inventory: held in C now (edu_store, raw_index), or the older builders
        assert calls.get('edu_store_scan') or calls.get('edu_day_part'), calls
        assert calls.get('raw_index_new') or calls.get('raw_inventory'), calls
        assert snapshots[0][2]['2026-11-03'] or snapshots[0][2]['2026-11-04']   # the day maps are not trivially empty
