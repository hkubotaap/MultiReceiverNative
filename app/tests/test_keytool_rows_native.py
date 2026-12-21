# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_rows.exe (keytool/list_rows.cpp) against key_tool.py: recording_row, KeyTool._row_details, _sort_value and sort_files on temporary recording trees."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_keytool_filters_native as base  # noqa: E402  (the tree builder and the Tk-free KeyTool stub live there)

key_tool = base.key_tool
APP = base.APP
NATIVE = base.NATIVE
EXE = next((p for p in (NATIVE / "bin" / "keytool_rows.exe", NATIVE / "build" / "keytool_rows.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_rows.exe is not built")

COLUMNS = ["time", "ch", "freq", "dur", "csm", "uc", "secret", "crc", "level", "loss", "gap", "bogus"]


def run(request):
    done = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def jsonable(value):
    if isinstance(value, tuple):
        return [jsonable(v) for v in value]
    return value


@pytest.mark.parametrize("seed", range(10))
def test_rows_details_and_order_match_the_python(seed, tmp_path, monkeypatch):
    rng = random.Random(500 + seed)
    raws = base.build(tmp_path, rng)
    # a usage log so that some recordings have a level
    from core.analysis.reception_levels import recording_key
    import time
    rows = ["開始,秒,名,周波数,受信レベル(dB)"]
    usable = [p for p in raws[::2] if recording_key(p)]
    for path in usable:
        started, hz = recording_key(path)
        rows.append(",".join([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)), "5", "x", f"{hz / 1e6:.5f}", str(rng.choice([3.5, -2, 12.25]))]))
    days = {}
    for line, path in zip(rows[1:], usable):
        days.setdefault(line[:10], []).append(line)
    for day, lines in days.items():
        (tmp_path / "monitor" / f"usage_{day}.csv").write_text("\n".join([rows[0]] + lines) + "\n", encoding="utf-8")
    keys = ["200100002,,12345", "# c"]
    (tmp_path / "manual_keys.csv").write_text("csm,freq_hz,key,user\n" + "\n".join(rng.sample(keys, 2)) + "\n")
    for attr, name in (("MANUAL_KEYS_CSV", "manual_keys.csv"),):
        monkeypatch.setattr(key_tool, attr, str(tmp_path / name))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    alias = {"200100002": "局A", "ab": "局B"}
    user_alias = {5: "山田", 0: ""}
    stub = key_tool.KeyTool.__new__(key_tool.KeyTool)
    stub.__dict__.update(tk=None, _hdr_cache={}, _sec_cache={}, _edu_path_cache={}, _edu_cache={}, alias=alias, user_alias=user_alias, makers={}, _filters={}, _time_filter=None, _tod_filter=None, _dur_filter=None,
                         _level_filter=None, _levels=base.ReceptionLevels(str(tmp_path)), _size_seen={}, _raw_mtime={}, _dur_cache={})
    extra = [str(tmp_path / "raw" / "plainname.t98raw")]
    (tmp_path / "raw" / "plainname.t98raw").write_bytes(b"\x00" * 10)
    paths = raws + extra
    frequencies = [351362500, 351200000, 351031250, 351168750, 467012500, 154443750, 154600000, 12345678, 467000000, 467400000]
    want_rows = []
    for p in paths:
        duration = stub._raw_duration(p)
        keyed = {c: jsonable(stub._sort_value(p, c)) for c in COLUMNS}
        details = stub._row_details(p)
        want_rows.append({"row": list(key_tool.recording_row(p, duration)), "details": details, "keys": keyed})
    got = run(dict(data=str(tmp_path), alias=sorted(alias.items()), user_alias=sorted(user_alias.items()), paths=paths, columns=COLUMNS, frequencies=frequencies))
    for g, w in zip(got["rows"], want_rows):
        assert g["row"] == w["row"], (g["row"], w["row"])
        assert g["details"] == w["details"], (g["details"], w["details"])
        assert g["keys"] == w["keys"], (g["keys"], w["keys"])
    for column in COLUMNS:
        for desc in (False, True):
            want = key_tool.sort_files(paths, lambda p, c=column: stub._sort_value(p, c), desc)
            assert got["orders"][f"{column}:{'desc' if desc else 'asc'}"] == want, (column, desc)
    assert got["labels"] == [[key_tool.channel_label(f), key_tool.frequency_label(f), stub._user_label(f)] for f in frequencies]
