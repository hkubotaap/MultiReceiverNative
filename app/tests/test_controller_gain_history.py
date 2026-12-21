# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_gain_history.exe against app/gain_history.GainHistory."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_gain_history.exe", NATIVE / "build" / "controller_gain_history.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_gain_history.exe is not built")
sys.path.insert(0, str(APP))


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def state(rng, seq):
    value = dict(seq=seq, rms_dbfs=rng.uniform(-60, -5), clip=rng.choice([0, 0.0, 0.0005, 0.2, 1]), gain_db=rng.choice([20, 30.5, 40]), auto=rng.random() < .8)
    if rng.random() < .6:
        value["decision"] = rng.choice(["hold", "down", "up", "restore", None])
    if rng.random() < .5:
        value["step_db"] = rng.choice([0, -4, 2, 2.5, None])
    if rng.random() < .5:
        value["squelch_db"] = rng.choice([-63.5, -80, None, "x", 3])
    return value


def test_matches_the_python_history():
    from app.gain_history import GainHistory
    rng = random.Random(5)
    history, steps, expected, now, seq = GainHistory(), [], [], 1000.0, 0
    for number in range(400):
        now += rng.choice([0.5, 1.0, 1.0, 30.0, 700.0])
        roll = rng.random()
        if roll < .08:
            steps.append(dict(op="clear"))
            history.clear()
            expected.append(dict(op="clear"))
        candidate = rng.choice([state(rng, seq := seq + rng.choice([0, 1, 1])), None, {}, dict(seq=1), dict(state(rng, 5), clip=2), dict(state(rng, 6), auto="yes"),
                                dict(state(rng, 7), rms_dbfs=True)])
        steps.append(dict(op="feed", now=now, state=candidate))
        expected.append(dict(op="feed", fed=history.feed(candidate, now)))
        if number % 7 == 0:
            steps.append(dict(op="view", now=now + rng.choice([0, 0.3333])))
            expected.append(dict(op="view", view=history.view(steps[-1]["now"])))
    result = native(dict(steps=steps))
    assert result["ok"], result
    assert json.loads(json.dumps(result["steps"])) == json.loads(json.dumps(expected))
    assert any(step.get("fed") for step in expected) and any(step.get("view", {}).get("points") for step in expected)
