# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ start-argument builder (controller_start_args.exe) against the Python controller's _start: the backend_args the
controller hands the supervisor, for random profiles, bands, preferences, roles and gains."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "tests"))
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_start_args.exe", NATIVE / "build" / "controller_start_args.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_start_args.exe is not built")


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def python_float_repr_cases():
    return [0.0, -0.0, 1.0, 55.0, -100.0, 49.6, 1e16, 1.5e16, 123456789012345680.0, 1e-5, 0.0001, 0.00012345, 1e22, 5e-324, 1.7976931348623157e308,
            100.0, 0.1 + 0.2, 1 / 3, float(2 ** 53), -63.5, 12345.678, 9999999999999998.0, 1e15, 123456789.123456789]


def test_float_text_matches_python_repr():
    for value in python_float_repr_cases():
        reply = native(dict(preferences={}, profile="", band="", gain=value, squelch=value, auto_gain=True, hardware_agc=False))
        assert reply["ok"]
        assert reply["args"][reply["args"].index("--gain") + 1] == str(value), value
    rng = random.Random(1)
    for _ in range(300):
        value = rng.choice([rng.uniform(-200, 200), rng.uniform(-1e-3, 1e-3), round(rng.uniform(-120, 120), rng.randrange(0, 4)), rng.uniform(1, 10) * 10 ** rng.randrange(-8, 25)])
        reply = native(dict(preferences={}, profile="", band="", gain=value, squelch=0.0, auto_gain=True, hardware_agc=False))
        assert reply["args"][reply["args"].index("--gain") + 1] == str(value), value


def test_shlex_through_the_extra_arguments():
    import shlex
    rng = random.Random(2)
    pieces = ["--a", "b c", "'x y'", '"p q"', "\ ", "--k=v", "\\\\", '"a\\"b"', "'", '"', "\\", "#c", "ü", "  ", "\t"]
    for _ in range(400):
        text = "".join(rng.choice(pieces) + rng.choice(["", " ", "  "]) for _ in range(rng.randrange(0, 5)))
        try:
            want = ["--no-fsk"] if False else shlex.split(text)
        except ValueError:
            want = None
        reply = native(dict(preferences={"backend_args": text}, profile="", band="", gain=30.0, squelch=-25.0, auto_gain=True, hardware_agc=False))
        if want is None:
            assert not reply["ok"] and not reply["unsupported"], text
        else:
            assert reply["ok"] and reply["args"][-len(want):] == want if want else reply["ok"], (text, reply)


class Supervisor:
    def __init__(self, *args, **kwargs):
        self.options = kwargs
        self.exit_message = ""
        self.aggregator = None

    def start(self):
        pass

    def stop(self):
        pass

    def poll(self, timeout):
        pass

    def set_gain(self, *a):
        return True

    set_squelch = set_gain


def python_args(tmp_path, monkeypatch, profile, band, preferences, roles):
    from core.ui.controller import Controller, Preferences
    from core.ui.sleep_prevention import SleepInhibitor
    monkeypatch.setattr("core.ui.controller.frame_from_aggregator", lambda *a, **kw: None)
    own = Supervisor()
    c = Controller(APP, preferences=Preferences(memory=True), profile_directory=tmp_path, sleep_inhibitor=SleepInhibitor(supported=False),
                   factory=lambda *a, **kw: setattr(own, "options", kw) or own, holder_check=lambda: [])
    for name, value in preferences.items():
        c.preferences.set(name, value)
    if profile:
        c._apply(dict(action="profile_open", path=str(profile)))
    if band:
        c._apply(dict(action="band", value=band))
    c.audio.roles = lambda: {"priority": set(), "notify": set(), **{name: set(values) for name, values in roles.items()}}
    c.audio.configure_backend = lambda args: None
    try:
        c._apply(dict(action="start"))
    except Exception as exc:
        c.error = str(exc)
        return None, c
    if c.state != "running":
        return None, c
    args = own.options["backend_args"]
    c._stop()
    return args, c


def request_of(c, profile, band, preferences, roles):
    hackrf = c.hackrf_gains
    return dict(preferences=preferences, profile=str(c.profile or ""), band=c.band or "", gain=c.gain, squelch=c.squelch, auto_gain=c.auto_gain,
                hardware_agc=c.hardware_agc, hackrf=None if not hackrf else dict(lna=hackrf.lna, vga=hackrf.vga, amp=hackrf.amp),
                exclude=sorted(roles["exclude"]), mute=sorted(roles["mute"]), solo=sorted(roles["solo"]))


def random_case(rng, tmp_path, index):
    from core.rf import channel_plan
    driver = rng.choice(["rtlsdr", "rtlsdr", "hackrf"])
    lines = ["[sdr]", f"driver = '{driver}'"]
    if rng.random() < 0.5:
        lines.append(f"center_freq = {rng.choice([351331250.0, 467200000.0, 154500000.0])}")
    if rng.random() < 0.5:
        lines.append(f"tuner_gain = {rng.choice([30, 55, 49.5, 80, 20])}")
    if rng.random() < 0.3:
        lines.append(f"agc = {rng.choice(['true', 'false'])}")
    if rng.random() < 0.3:
        lines.append(f"auto_gain = {rng.choice(['true', 'false'])}")
    if driver == "hackrf" and rng.random() < 0.6:
        lines.append(f"lna_gain = {rng.choice([0, 16, 40])}\nvga_gain = {rng.choice([0, 20, 62])}\namp = {rng.choice(['true', 'false'])}")
    if rng.random() < 0.5:
        lines += ["[demod]", f"squelch_threshold = {rng.choice([-100, -63.5, -25])}"]
    # Unsupported RTL-SDR + all18 selection is tested at configuration time separately.
    bands = [b.key for b in channel_plan.BUILTIN_BANDS if driver != "rtlsdr" or b.key != "t99"]
    for key in rng.sample(bands, rng.randrange(0, 3)):
        lines += [f'[reception."{key}"]'] + [f"{name} = {rng.choice(['true', 'false'])}" for name in rng.sample(["fsk", "dqpsk", "iq_channel"], rng.randrange(0, 3))]
    path = tmp_path / f"c{index}.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    band = rng.choice(["", "", *bands])
    preferences = {}
    for name, choices in (("gain/call_hold", ["true", "false", True, "1"]), ("gain/max_db", ["0", "12", "150", "x", "-3", 25, " 7 "]),
                          ("demod/weak", ["true", "false"]), ("demod/dual", ["true", "false", "True"]), ("correct_iq", ["true", "false", False]),
                          ("backend_args", ["", "--foo bar", "--no-x 'a b'", "'unclosed", "--sample-rate 2000000", "--band=351"]),
                          ("dqpsk/enabled", ["true", "false"]), ("dqpsk/scan", ["true", "false"]), ("dqpsk/save_data", ["true", "false"]),
                          ("dqpsk/save_iq", ["true", "false"]), ("dqpsk/directory", ["data/dqpsk", "D:/x y/data"]),
                          ("dqpsk/frequencies", ["351.200", "351.2,351.30625", "", "abc", "351.2,,351.2", "0", "1e2", "351.2,351.3,351.4,351.5,351.6,351.7,351.8,351.9,352", " 351.2 ", "467.1", "154.5"])):
        if rng.random() < 0.4:
            preferences[name] = rng.choice(choices)
    freqs = [351200000, 351206250, 467000000, 154443750]
    roles = {name: set(rng.sample(freqs, rng.randrange(0, 3))) for name in ("exclude", "mute", "solo")}
    if rng.random() < 0.6:
        roles["solo"] = set()
    return path, band, preferences, roles


def test_the_arguments_match_the_python_controller(tmp_path, monkeypatch):
    rng = random.Random(23)
    seen = dict(ok=0, python_error=0, unsupported=0)
    for index in range(250):
        profile, band, preferences, roles = random_case(rng, tmp_path, index)
        want, c = python_args(tmp_path, monkeypatch, profile, band, preferences, roles)
        got = native(request_of(c, profile, band, preferences, roles))
        if got["ok"]:
            assert want is not None and got["args"] == want, (index, profile.read_text(), band, preferences, roles, want, got)
            seen["ok"] += 1
        elif got["unsupported"]:
            seen["unsupported"] += 1                      # left to the Python follower: only a start the Python code would also run
        else:
            assert want is None, (index, band, preferences, got)
            assert got["error"] == c.error, (index, got["error"], c.error)   # the message the window shows
            seen["python_error"] += 1
    assert seen["ok"] > 60 and seen["python_error"] > 5, seen
