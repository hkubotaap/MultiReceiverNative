# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_levels.exe (keytool/reception_levels.cpp) against core.analysis.reception_levels on generated usage logs and recording names."""
import json
from pathlib import Path
import random
import subprocess
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_levels.exe", NATIVE / "build" / "keytool_levels.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_levels.exe is not built")
sys.path.insert(0, str(APP))

from core.analysis import reception_levels as py  # noqa: E402


def native(data, names):
    done = subprocess.run([str(EXE)], input=json.dumps(dict(data=str(data), names=names), ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(done.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply


def stamp(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))


def build(tmp, rng):
    monitor = tmp / "monitor"
    monitor.mkdir()
    base = time.mktime((2026, 12, 11, 22, 0, 0, 0, 0, -1))
    frequencies = [351362500, 351087500, 467112500]
    names, rows = [], {}
    for _ in range(rng.randrange(20, 80)):
        started = base + rng.uniform(0, 3 * 3600)   # across midnight
        hz = rng.choice(frequencies)
        seconds = rng.choice([0.5, 3, 12.5, 40])
        level = rng.choice([3.5, 12, -2.25, 20.0, 7])
        rows.setdefault(time.strftime("%Y-%m-%d", time.localtime(started)), []).append([stamp(started), f"{seconds}", "x", f"{hz / 1e6:.5f}", f"{level}"])
        if rng.random() < .8:
            offset = rng.choice([0, 0.3, -2.5, 2.9, 3.5, -4, 8])
            at = started + offset
            micro = rng.randrange(0, 999999)
            names.append(f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(at))}_{micro:06d}_ch{rng.randrange(1, 90)}_{hz}_{rng.randrange(16**8):08x}.t98raw")
    for day, day_rows in rows.items():
        lines = [",".join(["開始", "秒", "名", "周波数", "受信レベル(dB)"])] + [",".join(r) for r in day_rows]
        lines += rng.sample(["bad,row", "2026-12-11 99:00:00,1,x,351.3625,5", "x,y,z,w,v", "", "2026-12-11 22:00:00,abc,x,351.3625,5", "2026-12-11 22:00:00,1,x,351.3625,"], rng.randrange(0, 4))
        (monitor / f"usage_{day}.csv").write_text("\n".join(lines) + "\n", encoding=rng.choice(["utf-8", "utf-8-sig"]))
    names += ["notanamedfile.t98raw", "20261211_220000_000000_ch1_35136_x.t98raw", "20261211_220000_000000_chx_351362500_ab.t98raw", "xx20261211_220000_000001_ch12_351362500_abc.t98raw"]
    return names


@pytest.mark.parametrize("seed", range(10))
def test_levels_match_the_python(seed, tmp_path):
    rng = random.Random(seed)
    names = build(tmp_path, rng)
    levels = py.ReceptionLevels(str(tmp_path))
    want_keys = [py.recording_key(n) for n in names]
    want_levels = [levels.level_db(n) for n in names]
    got = native(tmp_path, names)
    assert [None if k is None else (k[0], k[1]) for k in got["keys"]] == [None if k is None else (k[0], k[1]) for k in want_keys]
    assert got["levels"] == want_levels
    assert any(v is not None for v in want_levels)
