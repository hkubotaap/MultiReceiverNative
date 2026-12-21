# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's EyePattern (controller_eye.exe) against a Python Controller: the eye pattern status, the request, and the packet it relays."""
import base64
import json
from pathlib import Path
import random
import subprocess
import sys
import zlib
from types import SimpleNamespace

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_eye.exe", NATIVE / "build" / "controller_eye.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_eye.exe is not built")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tests"))

RASTER = [(slot, 351293750 + 6250 * slot) for slot in range(1, 9)]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def payload(rng, bad=False):
    image = np.frombuffer(rng.randbytes(64 * 96), dtype=np.uint8)
    img = base64.b64encode(zlib.compress(image.tobytes(), 6)).decode("ascii") if rng.random() < .8 else base64.b64encode(image.tobytes()).decode("ascii")
    state = {"w": 96, "h": 64, "range": 4.5, "img": img, "open": round(rng.uniform(0, 100), 1), "spread": round(rng.uniform(0, 100), 1),
             "offset_hz": round(rng.uniform(-300, 300), 1), "symbols": 100, "active": rng.random() < .7}
    if bad or rng.random() < .1:
        state = rng.choice([dict(state, w=95), dict(state, img="!!"), dict(state, open=float("inf")) if False else dict(state, open=None), {k: v for k, v in state.items() if k != "spread"},
                            dict(state, img=base64.b64encode(b"x" + b"junk").decode())])
    return state


def script(rng):
    steps = []
    serials = {}
    for number in range(rng.randint(60, 120)):
        roll = rng.random()
        if roll < .1:
            steps.append(dict(op="set", state=rng.choice(["running", "running", "stopped", "starting"]), supervisor=rng.random() < .9, accept=rng.random() < .8,
                              receiving=[[slot, rng.random() < .4] for slot, _f in RASTER], rf_mode=rng.choice(["local", "local", "server", "client"])))
        elif roll < .35:
            request = rng.choice([
                dict(open=rng.choice([True, False, None, "x"])), dict(selection=rng.choice([[0, 1], [3], [], [99], "x", [True], [1, 1, 2]])),
                dict(only_calls=rng.choice([True, False, 1])), dict(include_idle=rng.choice([True, False, "x"])),
                dict(persistence=rng.choice([0, 60, 90, 91, True, "x"])), dict(tile_size=rng.choice(["S", "M", "L", "XL", 3])),
                dict(keep_seconds=rng.choice([0, 300, 1800, 1801, -1])), dict(open=True, selection=[0, 2], include_idle=True), {}])
            steps.append(dict(op="request", request=dict(request, action="eye")))
        elif roll < .5:
            steps.append(dict(op="status"))
        elif roll < .55:
            steps.append(dict(op="start"))
        else:
            eyes = []
            for index in sorted(rng.sample(range(0, 9), rng.randint(0, 4))):   # the C++ aggregator keeps its eyes ordered by channel
                if rng.random() < .6:
                    serials[index] = serials.get(index, 0) + 1
                eyes.append([index, serials.setdefault(index, 1), payload(rng)])
            steps.append(dict(op="tick", eyes=eyes))
        if rng.random() < .2:
            steps.append(dict(op="status"))
    steps.append(dict(op="status"))
    return steps


def python_side(steps, prefs):
    from core.pipeline.multi_stack_dashboard import ChannelView  # noqa: F401
    from core.ui.replay import Channel
    from test_controller_usage_status import make_controller
    from core.rf.channel_plan import channel_labels
    c = make_controller([dict(channel_id=1, number=1, group="CH", frequency_hz=351293750.0)])
    for key, value in prefs.items():
        c.preferences.set(key, value)
    c.channels = [Channel(slot, slot, "CH", float(f)) for slot, f in RASTER]
    c.mock = False
    state = SimpleNamespace(accept=True, sent=[], aggregator=SimpleNamespace(eye={}))
    state.set_eye_channels = lambda channels, idle=False: (state.sent.append(dict(channels=[float(x) for x in channels], idle=bool(idle))), state.accept)[1]
    c.supervisor = state
    c.state = "running"
    c._last_receiving = ()
    labels = {str(k): v for k, v in channel_labels({str(slot): f for slot, f in RASTER}).items()}
    out = []
    for step in steps:
        entry = dict(op=step["op"])
        if step["op"] == "set":
            c.state = step["state"]
            c.supervisor = state if step["supervisor"] else None
            state.accept = step["accept"]
            by_slot = dict(step["receiving"])
            c._last_receiving = tuple(by_slot[slot] for slot, _f in RASTER)
            c.preferences.set("rf_mode", step["rf_mode"])
        elif step["op"] == "request":
            c.eye_bytes = b""
            try:
                c._apply(dict(step["request"]))
                entry["error"] = None
            except ValueError as error:
                entry["error"] = str(error)
            entry["body"] = c.eye_bytes[5:].hex() if c.eye_bytes else None
        elif step["op"] == "status":
            entry["status"] = c._eye_status()
        elif step["op"] == "start":
            c._eye_pending, c._eye_calls = True, None
            c._eye_seen.clear()
        elif step["op"] == "tick":
            if c.supervisor is not None:
                c.supervisor.aggregator.eye = {index: (serial, payload) for index, serial, payload in step["eyes"]}
            before = c.eye_sequence
            c._eye_tick()
            entry["body"] = c.eye_bytes[5:].hex() if c.eye_sequence != before else None
        out.append(entry)
    return out, state.sent, labels


@pytest.mark.parametrize("seed", range(8))
def test_matches_the_python_controller(seed):
    rng = random.Random(2100 + seed)
    prefs = {}
    if rng.random() < .5:
        prefs.update({"eye/persistence": rng.choice(["30", "x"]), "eye/tile_size": rng.choice(["S", "Q"]), "eye/only_calls": rng.choice(["false", "true"])})
    if rng.random() < .5:
        prefs["eye/channels/351300000_8"] = rng.choice(["0,1,2", "x", "5,99", ""])
    steps = script(rng)
    expected, py_sent, labels = python_side(steps, prefs)
    result = native(dict(raster=RASTER, labels=labels, preferences=prefs, steps=steps))
    assert result["ok"], result
    assert len(result["steps"]) == len(expected)
    bodies = 0
    for number, (want, have) in enumerate(zip(expected, result["steps"])):
        for key in ("error", "body", "status"):
            if key in want:
                assert have.get(key) == json.loads(json.dumps(want[key])), (number, key, steps[number])
        bodies += want.get("body") is not None
    assert result["sent"] == py_sent
    assert bodies, "no eye packet was produced"


@pytest.mark.parametrize('width',[80,120,159,160,245,640,0,79,641,True,'240'])
def test_continuous_tile_width_is_saved_and_validated(width):
    steps=[dict(op='request',request=dict(action='eye',open=True)),
           dict(op='request',request=dict(action='eye',tile_width=width)),dict(op='status')]
    expected,_,labels=python_side(steps,{})
    result=native(dict(raster=RASTER,labels=labels,preferences={},steps=steps))
    assert result['ok'],result
    for want,have in zip(expected,result['steps']):
        for key in ('error','status'):
            if key in want:assert have[key]==want[key]
    valid=isinstance(width,int) and not isinstance(width,bool) and 80<=width<=640
    assert result['steps'][-1]['status']['tile_width']==(width if valid else 0)
