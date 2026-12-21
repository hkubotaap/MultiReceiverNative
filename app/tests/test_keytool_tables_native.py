# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_tables.exe (keytool/tables.cpp) against key_tool.py: config, the alias CSVs and the manual key bindings, read and written byte for byte."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_tables.exe", NATIVE / "build" / "keytool_tables.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_tables.exe is not built")
sys.path.insert(0, str(APP))

key_tool = pytest.importorskip("key_tool")


def native(data, steps):
    done = subprocess.run([str(EXE)], input=json.dumps(dict(data=str(data), steps=steps), ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply["results"]


@pytest.fixture
def python_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(key_tool, "DATA_DIR", str(tmp_path))
    for name, attr in (("csm_alias.csv", "CSM_ALIAS_CSV"), ("user_alias.csv", "USER_ALIAS_CSV"), ("maker_codes.csv", "MAKER_CODES_CSV"), ("manual_keys.csv", "MANUAL_KEYS_CSV"), ("key_tool_config.json", "CONFIG_PATH")):
        monkeypatch.setattr(key_tool, attr, str(tmp_path / name))
    return key_tool


NAMES = ["局A", " spaced ", "a,b", 'q"uote', "x\ny", "", "日本語", "plain", "#hash", "csm1"]


def random_text(rng):
    lines = rng.choice([["# comment", "csm,alias"], ["csm,freq_hz,key,user"], []])
    for _ in range(rng.randrange(0, 14)):
        kind = rng.choice(["csm", "freq", "user", "bad", "blank", "comment", "quoted"])
        key = rng.choice(["12345", "10-12345", "0", "-5", "99999", "x", " 7 ", "3-00007", "16-1"])
        if kind == "csm":
            lines.append(f"{rng.choice(['200100002', ' 300 ', 'ab'])},,{key}")
        elif kind == "freq":
            lines.append(f",{rng.choice(['351362500', ' 351087500 ', 'x'])},{key}")
        elif kind == "user":
            lines.append(f",,{key},{rng.choice(['5', ' 12', 'z', '-1'])}")
        elif kind == "bad":
            lines.append(rng.choice(["a,b", ",", "just", ",,,"]))
        elif kind == "blank":
            lines.append("")
        elif kind == "comment":
            lines.append("# " + key)
        else:
            lines.append(f'"{rng.choice(["200100002", "x,y"])}",,"{key}"')
    ending = rng.choice(["\n", "\r\n"])
    return ("﻿" if rng.random() < .3 else "") + ending.join(lines) + rng.choice(["", ending])


@pytest.mark.parametrize("seed", range(25))
def test_bindings_follow_the_python(seed, tmp_path, python_tool):
    rng = random.Random(seed)
    (tmp_path / "manual_keys.csv").write_text(random_text(rng), encoding="utf-8", newline="")
    steps = [dict(op="bindings"), dict(op="manual_full")]
    for _ in range(rng.randrange(1, 6)):
        kind = rng.choice(["csm", "freq", "user"])
        value = rng.choice(["200100002", "300", "351362500", "5", "12", "ab"])
        steps.append(dict(op="set_binding", kind=kind, value=value, key=rng.choice([0, -1, 12345, (3 << 15) | 777, (15 << 15) | 32767, 7])))
        steps.append(dict(op="bindings"))
    # the Python on its own copy
    mine = tmp_path / "py"
    mine.mkdir()
    (mine / "manual_keys.csv").write_bytes((tmp_path / "manual_keys.csv").read_bytes())
    python_tool.MANUAL_KEYS_CSV = str(mine / "manual_keys.csv")
    python_tool.DATA_DIR = str(mine)
    want = []
    for step in steps:
        if step["op"] == "bindings":
            want.append([list(b) for b in python_tool.load_key_bindings()])
        elif step["op"] == "manual_full":
            by_csm, by_freq, by_user = python_tool.load_manual_keys_full()
            want.append([sorted(map(list, by_csm.items())), sorted(map(list, by_freq.items())), sorted(map(list, by_user.items()))])
        else:
            value = step["value"]
            python_tool.set_key_binding(step["kind"], value if step["kind"] == "csm" else value, step["key"])
            want.append(None)
    got = native(tmp_path, steps)
    for step, g, w in zip(steps, got, want):
        if step["op"] == "manual_full":
            g = [sorted(map(list, part)) for part in g]
        assert g == w, (step, g, w)
    assert (tmp_path / "manual_keys.csv").read_bytes() == (mine / "manual_keys.csv").read_bytes()


def alias_text(rng, header, comment):
    lines = [comment] if rng.random() < .5 else []
    lines.append(header)
    for _ in range(rng.randrange(0, 8)):
        lines.append(rng.choice(["5,局A", " 7 , name ", "x,bad", "12,", ",x", '"3","quo,te"', "#9,c", "256,日本語", "csm9,csm", "-4,neg", "1"]))
    ending = rng.choice(["\n", "\r\n"])
    return ("﻿" if rng.random() < .3 else "") + ending.join(lines) + ending


@pytest.mark.parametrize("seed", range(20))
def test_alias_tables_follow_the_python(seed, tmp_path, python_tool):
    rng = random.Random(100 + seed)
    for name, header in (("user_alias.csv", "user,alias"), ("maker_codes.csv", "code,name")):
        (tmp_path / name).write_text(alias_text(rng, header, "# c"), encoding="utf-8", newline="")
    csm_lines = ["csm,alias", *rng.sample(["200100002,局A", " 300 ,b", "x,", ",y", '"a,b",c', "#no,x", "csm9,z", "日本,語"], rng.randrange(0, 6))]
    (tmp_path / "csm_alias.csv").write_text(rng.choice(["\n", "\r\n"]).join(csm_lines) + "\n", encoding="utf-8", newline="")
    mapping = {rng.choice(NAMES): rng.choice(NAMES) for _ in range(rng.randrange(0, 6))}
    numbers = {rng.randrange(0, 520): rng.choice(NAMES) for _ in range(rng.randrange(0, 6))}
    steps = [dict(op="load_csm"), dict(op="load_user"), dict(op="load_maker"),
             dict(op="save_csm", map=sorted(map(list, mapping.items()))), dict(op="save_user", map=sorted(map(list, numbers.items()))), dict(op="save_maker", map=sorted(map(list, numbers.items()))),
             dict(op="load_csm"), dict(op="load_user"), dict(op="load_maker")]
    py = tmp_path / "py"
    py.mkdir()
    for name in ("csm_alias.csv", "user_alias.csv", "maker_codes.csv"):
        (py / name).write_bytes((tmp_path / name).read_bytes())
    for name, attr in (("csm_alias.csv", "CSM_ALIAS_CSV"), ("user_alias.csv", "USER_ALIAS_CSV"), ("maker_codes.csv", "MAKER_CODES_CSV")):
        setattr(python_tool, attr, str(py / name))
    python_tool.DATA_DIR = str(py)
    want = []
    for step in steps:
        op = step["op"]
        if op == "load_csm":
            want.append(sorted(map(list, python_tool.load_csm_alias().items())))
        elif op == "load_user":
            want.append(sorted(map(list, python_tool.load_user_alias().items())))
        elif op == "load_maker":
            want.append(sorted(map(list, python_tool.load_maker_codes().items())))
        elif op == "save_csm":
            python_tool.save_csm_alias({k: v for k, v in mapping.items()}); want.append(None)
        elif op == "save_user":
            python_tool.save_user_alias(dict(numbers)); want.append(None)
        else:
            python_tool.save_maker_codes(dict(numbers)); want.append(None)
    got = native(tmp_path, steps)
    for step, g, w in zip(steps, got, want):
        assert (sorted(map(list, g)) if g else g) == w, (step, g, w)
    for name in ("csm_alias.csv", "user_alias.csv", "maker_codes.csv"):
        assert (tmp_path / name).read_bytes() == (py / name).read_bytes(), name


@pytest.mark.parametrize("config", [{}, {"geometry": "1200x800+10+20", "volume": 0.5, "name": "日本語", "nested": {"a": [1, 2, {"b": None}], "t": True}}, {"x": 1.5, "y": -2}])
def test_config_round_trips_like_the_python(config, tmp_path, python_tool):
    native(tmp_path, [dict(op="save_config", config=config)])
    py = tmp_path / "py"
    py.mkdir()
    python_tool.CONFIG_PATH = str(py / "key_tool_config.json")
    python_tool.DATA_DIR = str(py)
    python_tool.save_config(config)
    assert (tmp_path / "key_tool_config.json").read_bytes() == (py / "key_tool_config.json").read_bytes()
    assert native(tmp_path, [dict(op="load_config")])[0] == python_tool.load_config()
    assert native(tmp_path / "none", [dict(op="load_config")])[0] == {}
