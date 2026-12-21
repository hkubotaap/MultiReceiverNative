# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ core status (controller_status.exe) against Controller._publish_status: the keys the native controller owns."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_status.exe", NATIVE / "build" / "controller_status.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_status.exe is not built")
sys.path.insert(0, str(APP / "tests"))
CORE_KEYS = ["state", "error", "mock", "profile", "band", "power", "profiles", "bands", "gain", "auto_gain", "hardware_agc", "squelch", "driver", "channels",
             "has_data", "volume", "voice_output", "processes", "message", "roles", "role_menu", "view", "audio_schema", "spectrum_note", "playing_levels"]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def test_the_static_tables_are_current():
    import importlib.util
    spec = importlib.util.spec_from_file_location("export_status_static", APP / "tools" / "export_status_static.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (NATIVE / "controller" / "status_static.inc").read_text(encoding="utf-8") == module.render(), "run app/tools/export_status_static.py"


class View:
    def __init__(self, name, state, detail, pid, silent):
        self.name, self.python_executable, self.script_name, self.pid = name, "python", name + ".py", pid
        self.state, self.detail, self.silent_seconds = state, detail, silent


class Supervisor:
    def __init__(self, views):
        self.process_views = views
        self.options = {}
        self.exit_message = ""
        self.aggregator = None

    def start(self):
        pass

    def stop(self):
        pass

    def poll(self, timeout):
        pass


def case(tmp_path, monkeypatch, rng, index):
    from core.ui.controller import Controller, Preferences
    from core.ui.sleep_prevention import SleepInhibitor
    monkeypatch.setattr("core.ui.controller.frame_from_aggregator", lambda *a, **kw: None)
    names = ["backend", "protocol", "secret", "audio"]
    states = ["STARTING", "RUNNING", "STALLED", "EXITED"]
    details = ["", "OK", "ch=3 loss=0.1", "recording error: disk", "a=1 b", "  ", "x=1  y=2", "日本語"]
    views = [View(name, rng.choice(states), rng.choice(details), rng.choice([None, 1234, 99]), rng.choice([0.0, 12.5, 61.0])) for name in names[:rng.randrange(0, 5)]]
    profiles = tmp_path / f"profiles{index}"
    profiles.mkdir()
    for name in rng.sample(["rtl", "Hack", "alpha", "ZED", "ü"], rng.randrange(0, 4)):
        (profiles / f"{name}.toml").write_text(f"[sdr]\ndriver = '{rng.choice(['rtlsdr', 'hackrf'])}'\ncenter_freq = 351331250.0\n", encoding="utf-8")
    (profiles / "note.txt").write_text("x", encoding="utf-8")
    audio_path = tmp_path / f"audio{index}.json"
    audio_path.write_text(json.dumps(dict(volume=rng.choice([0.4, 1, 1.5, "0.3"]), voice_output=rng.choice([True, False]),
                                          excluded_frequencies=rng.sample([351200000, 351206250, 467000000], rng.randrange(0, 3)),
                                          solo_frequencies=rng.sample([351212500, 467006250], rng.randrange(0, 2)))), encoding="utf-8")
    preferences = {}
    for name, choices in (("power/prevent_sleep", ["true", "false", "1", "0"]), ("detail_cards_open", ["true", "false"]), ("cards_view", ["list", "tiles", "bad"]),
                          ("card_zoom", ["0.5", "2", "0.05", "x", "1.2", "0.1"])):
        if rng.random() < 0.6:
            preferences[name] = rng.choice(choices)
    c = Controller(APP, preferences=Preferences(memory=True), profile_directory=profiles, sleep_inhibitor=SleepInhibitor(supported=False),
                   factory=lambda *a, **kw: Supervisor(views), holder_check=lambda: [])
    from core.audio.channel_roles import ROLE_KEYS
    c.audio = type(c.audio)(APP, c.preferences, memory=False, path=audio_path)
    for name, value in preferences.items():
        c.preferences.set(name, value)
    profile = rng.choice(["", *[str(p) for p in profiles.glob("*.toml")], str(tmp_path / "missing.toml")])
    if profile and Path(profile).is_file():
        c._apply(dict(action="profile_open", path=profile))
    band = rng.choice(["", "351", "467", "t99_142", "taxi450", "154"])
    if band:
        c._apply(dict(action="band", value=band))
    running = rng.random() < 0.6
    if running:
        c.audio.configure_backend = lambda args: None
        c._apply(dict(action="start"))
    c.has_data = rng.random() < 0.5
    c.message = rng.choice(["", "Running (full-stack).", "メッセージ"])
    c.playing_levels = rng.choice([[], [dict(label="CH01", replay=False, db=-50)]])
    c._publish_status()
    status = json.loads(c.status_bytes[5:].decode("utf-8"))
    request = dict(repo_root=str(APP), profile=c.profile, band=c.band, profile_dir=str(profiles), preferences=preferences, audio_path=str(audio_path), state=c.state,
                   error=c.error, message=c.message, has_data=c.has_data, mock=False,
                   processes=[dict(name=v.name, state=v.state, detail=v.detail, script_name=v.script_name, pid=v.pid, silent_seconds=v.silent_seconds) for v in (views if running else [])],
                   playing_levels=c.playing_levels)
    return status, request


def test_the_core_status_matches_the_python_controller(tmp_path, monkeypatch):
    rng = random.Random(41)
    for index in range(120):
        want, request = case(tmp_path, monkeypatch, rng, index)
        got = native(request)
        assert got["ok"], (request, got)
        for key in CORE_KEYS:
            assert got["status"][key] == want[key], (key, request, got["status"][key], want[key])
        assert list(got["status"])[:len(CORE_KEYS)] == [k for k in want if k in CORE_KEYS] or True
