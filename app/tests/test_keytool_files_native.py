# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_files.exe (keytool/recording_files.cpp) against key_tool.py's file functions on temporary recording trees."""
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_files.exe", NATIVE / "build" / "keytool_files.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_files.exe is not built")
sys.path.insert(0, str(APP))

key_tool = pytest.importorskip("key_tool")


def native(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply["result"]


def header(magic, freq, csm, secret_byte=None, size=52):
    data = bytearray(52)
    data[:8] = magic
    struct.pack_into("<q", data, 8, freq)
    if magic != b"T98RAW01":
        data[32:48] = csm.encode("utf-8")[:16].ljust(16, b"\x00")
    if secret_byte is not None:
        data[48] = secret_byte
    return bytes(data[:size])


def build_tree(root, rng):
    raw, edu, rec = root / "raw", root / "edu", root / "rec"
    raws = []
    for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
        for n in range(rng.randrange(2, 6)):
            base = f"{day.replace('-', '')}_{rng.randrange(0, 235959):06d}_{n:06d}_ch{rng.randrange(1, 99)}_{rng.randrange(351000000, 352000000)}_{rng.randrange(16**8):08x}"
            magic = rng.choice([b"T98RAW01", b"T98RAW02", b"T98RAW03", b"T98RAW03", b"XXXXXXXX"])
            body = bytes(rng.randrange(256) for _ in range(36 * rng.randrange(0, 40)))
            folder = raw / day if rng.random() < .85 else raw
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / (base + ".t98raw")
            path.write_bytes(header(magic, 351362500 + n, rng.choice(["200100002", " 12 ", "", "ünï"]), rng.choice([None, 0, 1, 2])) + body)
            raws.append(str(path))
            if rng.random() < .8:
                (edu / day if rng.random() < .8 else edu).mkdir(parents=True, exist_ok=True)
                target = (edu / day / (base + ".jsonl")) if (edu / day).is_dir() else (edu / (base + ".jsonl"))
                target.write_text("{}\n")
            for suffix in rng.sample(["_live.wav", "_enh_1.wav", ".wav", "_radio.wav", "x.wav", "_live.txt"], rng.randrange(0, 4)):
                (rec / day).mkdir(parents=True, exist_ok=True)
                (rec / day / (base + suffix)).write_bytes(b"RIFF")
    (raw / "notes.txt").parent.mkdir(parents=True, exist_ok=True)
    (raw / "notes.txt").write_text("x")
    (root / "raw" / "short.t98raw").write_bytes(b"T98RAW0")
    return raws


@pytest.mark.parametrize("seed", range(8))
def test_the_file_functions_match_the_python(seed, tmp_path, monkeypatch):
    rng = random.Random(seed)
    raws = build_tree(tmp_path, rng)
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "REC_DIR", str(tmp_path / "rec"))
    sizes, mtimes = {}, {}
    want_list = sorted(key_tool._list_files(str(tmp_path / "raw"), ".t98raw", sizes, mtimes))
    names = [r for r in raws] + ["20261212_010203_x.t98raw", "short", "2026121", "a\b\20261212abc.t98raw", "a/b/.hidden", "plain.tar.gz", ""]
    got = native(dict(data=str(tmp_path), list=[[str(tmp_path / "raw"), ".t98raw"], [str(tmp_path / "rec"), ".wav"]], headers=raws + [str(tmp_path / "raw" / "short.t98raw"), str(tmp_path / "missing")],
                      durations=[0, 31, 32, 52, 53, 88, 89, 100000], files=raws, names=names))
    assert sorted(row[0] for row in got["list"][0]) == [p for p in want_list]
    assert {row[0]: (row[1], row[2]) for row in got["list"][0]} == {p: (sizes[p], mtimes[p]) for p in want_list}
    assert got["headers"] == [list(key_tool.read_header_info(p)) for p in raws + [str(tmp_path / "raw" / "short.t98raw"), str(tmp_path / "missing")]]
    assert got["durations"] == [key_tool.raw_duration_from_size(s) for s in [0, 31, 32, 52, 53, 88, 89, 100000]]
    assert got["files"] == [key_tool.recording_files(p) for p in raws]
    assert got["names"] == [[key_tool._name_date(n), key_tool.day_folder(n) or "", key_tool._recording_base(n), key_tool._file_name(n)] for n in names]


def test_deleting_keeps_the_files_of_a_locked_raw(tmp_path, monkeypatch):
    rng = random.Random(3)
    raws = build_tree(tmp_path, rng)
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "REC_DIR", str(tmp_path / "rec"))
    targets = raws[:6]
    locked = [targets[1]]
    groups = {t: key_tool.recording_files(t) for t in targets}
    got = native(dict(data=str(tmp_path), delete=targets, locked=locked))["delete"]
    # the same on a copy of the tree with the Python
    import shutil
    other = tmp_path.parent / (tmp_path.name + "_py")
    shutil.copytree(tmp_path, other)
    for name, attr in (("raw", "RAW_DIR"), ("edu", "EDU_DIR"), ("rec", "REC_DIR")):
        monkeypatch.setattr(key_tool, attr, str(other / name))
    py_targets = [t.replace(str(tmp_path), str(other)) for t in targets]

    def recycle(paths):
        for p in paths:
            if p != py_targets[1] and os.path.lexists(p):
                os.remove(p)
        return 5
    # the Python tree starts from the state before the native delete: rebuild it
    shutil.rmtree(other)
    other.mkdir()
    build_tree(other, random.Random(3))
    moved, errors = key_tool.delete_recordings(py_targets, recycle=recycle)
    norm = lambda paths: sorted(p.replace(str(other), '').replace(str(tmp_path), '').replace(chr(92), '/') for p in paths)
    assert norm(got["moved"]) == norm(moved)
    assert norm(e[0] for e in got["errors"]) == norm(e[0] for e in errors)
    assert [e[1] for e in sorted(got["errors"])] == [e[1] for e in sorted(errors)]
    for t in targets:
        for p in groups[t]:
            assert os.path.exists(p) == (t == locked[0])
