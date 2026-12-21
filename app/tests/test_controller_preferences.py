# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ Preferences (controller_preferences.exe) against core.ui.controller.Preferences: the bytes of settings.json after a series
of writes, and what get() returns."""
import json
from pathlib import Path
import random
import subprocess

import pytest

import core.ui.controller as controller

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_preferences.exe", NATIVE / "build" / "controller_preferences.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_preferences.exe is not built")


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def test_writes_and_reads_match(tmp_path, monkeypatch):
    root = tmp_path / "dist"
    (root / "config" / "profiles").mkdir(parents=True)
    monkeypatch.setattr(controller, "DISTRIBUTION_ROOT", root)
    rng = random.Random(51)
    names = ["gain/auto", "gain/tuner_db", "demod/squelch", "band", "profile_path", "cards_view", "card_zoom", "power/prevent_sleep", "detail_cards_open", "ünï/key", "z", "A"]
    inside = str(root / "config" / "profiles" / "rtl.toml")
    values = [True, False, 0, 12, -3, 55.0, -100.0, 0.61, 1e-7, 1e22, "text", "日本語 \"quoted\" \\ back\ttab", "", inside, str(tmp_path / "outside.toml"), "relative/p.toml", "351", "t99_142"]
    for index in range(60):
        want_path, got_path = tmp_path / f"want{index}.json", tmp_path / f"got{index}.json"
        for path in (want_path, got_path):
            if rng.random() < 0.0:
                path.write_text("{}")
        python = controller.Preferences(path=want_path)
        ops, expected = [], []
        for _ in range(rng.randrange(1, 12)):
            name = rng.choice(names)
            if rng.random() < 0.7:
                value = rng.choice(values)
                python.set(name, value)
                ops.append(dict(op="set", name=name, value=value))
                expected.append(None)
            else:
                ops.append(dict(op="get", name=name, default=rng.choice([None, "d", 5, True])))
                expected.append(python.get(name, ops[-1]["default"]))
        reply = native(dict(path=str(got_path), root=str(root), ops=ops))
        assert reply["ok"], reply
        assert reply["results"] == expected, (ops, reply["results"], expected)
        assert (got_path.read_bytes() if got_path.exists() else None) == (want_path.read_bytes() if want_path.exists() else None), ops
