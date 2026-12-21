# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Differential checks runnable with both packaged and development Python."""
import json
import random
import statistics
import time
from unittest.mock import patch
from core.audio import metadata_json as target


def corpus():
    rng = random.Random(1249)
    def value(depth=0):
        leaves = [None, True, False, rng.randrange(-10**30, 10**30), rng.random(), "voice\u58f0\U0001f600\n\x00"]
        if depth > 3:
            return rng.choice(leaves)
        kind = rng.randrange(4)
        if kind == 0:
            return [value(depth+1) for _ in range(rng.randrange(5))]
        if kind == 1:
            return {str(i): value(depth+1) for i in range(rng.randrange(5))}
        return rng.choice(leaves)
    rows = [json.dumps(value(), ensure_ascii=bool(i%2)) for i in range(2500)]
    rows += [r'{"x":1,"x":2,"y":3}', r'"\ud800"', r'"\ud83d\ude00"', r'"\/\b\f\n\r\t\\\""',
             '-0.0', '1e999', '1e-999', 'NaN', 'Infinity', '-Infinity', str(10**1000)]
    return rows


def test_valid_native():
    assert target.library() is not None
    rows = corpus()
    expected = [json.dumps(json.loads(row), ensure_ascii=True) for row in rows]
    with patch.object(target.json, "loads", side_effect=AssertionError("reference fast path")):
        actual = [json.dumps(target.loads(row, native=True), ensure_ascii=True) for row in rows]
    assert actual == expected


def test_errors_and_fallback():
    invalid = ['', '01', '[1,]', '{"a":1,}', 'true false', '"a\x00b"', r'"\u00GG"', r'"\x00"', '\ufeff{}', '[', '{1:2}', '+1', '.2', '1.', '1e', '--1']
    for row in invalid:
        try:
            json.loads(row)
        except ValueError as expected:
            try:
                target.loads(row, native=True)
            except ValueError as actual:
                assert type(actual) is type(expected) and str(actual) == str(expected), repr(row)
            else:
                raise AssertionError(repr(row))
    for row in ['['*300+'0'+']'*300, '"\ud800"', '1'*4500]:
        try:
            expected = json.loads(row)
        except ValueError as expected_error:
            try:
                target.loads(row, native=True)
            except ValueError as actual_error:
                assert str(actual_error) == str(expected_error)
            else:
                raise AssertionError("missing integer limit")
        else:
            assert target.loads(row, native=True) == expected
    with patch.object(target, "library", return_value=None):
        assert target.loads('{"unknown":[1,true,null]}', native=True) == {"unknown":[1,True,None]}


def test_mutated_json_never_accepts_invalid_syntax():
    module = target.library()
    rng = random.Random(481)
    seeds = corpus()[:500] + [r'{"a":"\u00AA","b":[1e-2,true,null]}']
    for i in range(20000):
        row = rng.choice(seeds)
        at = rng.randrange(len(row)+1)
        ch = rng.choice('0129eE+-.,:{}[]"\\Gx truefalse\x00')
        candidate = row[:at] + ch + row[at+(i%2):]
        try:
            reference = json.loads(candidate)
        except ValueError:
            try:
                module.loads(candidate.encode("utf-8"))
            except ValueError:
                pass
            else:
                raise AssertionError(repr(candidate))
        else:
            assert json.dumps(target.loads(candidate),ensure_ascii=True) == json.dumps(reference,ensure_ascii=True)


def test_repair_preserves_all_metadata_and_pcm():
    import tempfile
    from pathlib import Path
    from test_repair_output_native import make_recording
    from core.audio.recording_repair import repair_key_waiting_wav
    module = target.library()
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto", "koeori-c"):
            results = []
            for native in (True, False):
                root = Path(folder) / (engine + str(native))
                root.mkdir()
                paths = make_recording(root)
                rows = [json.loads(line) for line in paths[1].read_text(encoding="utf-8").splitlines()]
                for row in rows:
                    row["unknown"] = {"unicode":"\u58f0\U0001f600", "huge":10**100, "nested":[True,None,-0.0]}
                paths[1].write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in rows),encoding="utf-8")
                raw_before = paths[0].read_bytes()
                with patch.object(target, "library", return_value=module if native else None):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert paths[0].read_bytes() == raw_before
                assert not list(root.glob("*.tmp"))
                results.append((paths[1].read_bytes(),paths[2].read_bytes()))
                assert all(row["unknown"]["huge"] == 10**100 for row in map(json.loads,paths[1].read_text(encoding="utf-8").splitlines()))
            assert results[0] == results[1]


def benchmark():
    row = json.dumps({"type":"frame","F":1,"capture_playback":{"action":"wait","reason":"key"},"soft_bits":[0.1,-0.2]*36,"unknown":{"name":"voice","n":123}})
    results = {}
    for name, load in [("reference", json.loads), ("native", lambda x: target.loads(x,native=True))]:
        times=[]
        for _ in range(7):
            start=time.perf_counter()
            for i in range(10000): load(row)
            times.append((time.perf_counter()-start)*1000)
        results[name+"_10000_ms"]=statistics.median(times)
    return results


if __name__ == "__main__":
    test_valid_native()
    test_errors_and_fallback()
    test_mutated_json_never_accepts_invalid_syntax()
    test_repair_preserves_all_metadata_and_pcm()
    print(json.dumps(benchmark()))
