# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ AudioSettingsFile (controller_audio_settings.exe) against core.ui.audio_settings.AudioSettingsFile: the file after a series of
operations (values and key order), roles, volume, the data folder and the audio service's arguments."""
import json
import os
from pathlib import Path
import random
import subprocess

import pytest

from core.rf import channel_plan
from core.ui.audio_settings import AudioSettingsFile

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_audio_settings.exe", NATIVE / "build" / "controller_audio_settings.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_audio_settings.exe is not built")


class Prefs:
    def __init__(self, **values):
        self.values = values

    def get(self, name, default=None):
        return self.values.get(name, default)


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def test_voice_output_repeated_save_and_reload(tmp_path):
    path = tmp_path / "audio_settings.json"
    path.write_text(json.dumps({"voice_output": True, "unrelated": "keep"}), encoding="utf-8")
    for value in [False, True] * 10:
        got = native(dict(repo_root=str(APP), path=str(path), ops=[
            {"op": "update", "changes": {"voice_output": value}}, {"op": "reload"}]))
        assert got["ok"], got
        assert got["voice_output"] is value
        assert json.loads(path.read_text(encoding="utf-8")) == {"voice_output": value, "unrelated": "keep"}


def run_python(path, record_dir, mode, ops):
    try:
        settings = AudioSettingsFile(APP, Prefs(record_dir=record_dir, record_dir_mode=mode), path=path)
    except ValueError:
        return None
    for op in ops:
        if op["op"] == "set_role":
            settings.set_role(op["frequencies"], op["role"], op["enabled"])
        elif op["op"] == "clear_role":
            settings.clear_role(op["role"])
        elif op["op"] == "update":
            settings.update(remove=op.get("remove", ()), **op["changes"])
        elif op["op"] == "configure":
            args = (["--config", op["profile"]] if op.get("profile") else []) + (["--band", op["band"]] if op.get("band") else [])
            settings.configure_backend(args)
        elif op["op"] == "reload":
            settings.reload()
    return settings


def state_of(settings):
    return dict(values=settings.values, keys=list(settings.values), volume=settings.volume, voice_output=settings.voice_output,
                roles={role: sorted(values) for role, values in settings.roles().items()}, data_dir=str(settings.data_dir),
                service_args=list(settings.service_args()))


DATA_DIRS = [("data", ""), ("", ""), ("D:\\ai\\DCR_Receiver\\data", ""), ("D:/ai/DCR_Receiver/data", "absolute"), ("D:\\ai\\DCR_Receiver\\data", "relative"),
             ("D:\\Other\\Data", ""), ("sub/dir", ""), ("..\\sibling", ""), ("C:foo", ""), ("~/audio", ""), ("E:\\std-t98_grport_win\\data", ""),
             ("D:\\x\\.\\y\\..\\z", "absolute"), ("data\\", ""), (".", "")]


def test_the_data_folder_and_service_arguments(tmp_path):
    for record_dir, mode in DATA_DIRS:
        path = tmp_path / "audio_settings.json"
        want = run_python(path, record_dir, mode, [])
        got = native(dict(repo_root=str(APP), record_dir=record_dir, record_dir_mode=mode, path=str(path), ops=[]))
        assert (want is None) == (not got["ok"]), (record_dir, mode)
        if want is not None:
            assert got["data_dir"] == str(want.data_dir) and got["service_args"] == list(want.service_args()), (record_dir, mode, got["data_dir"], str(want.data_dir))


def test_the_default_path_is_the_data_folders_audio_settings():
    want = AudioSettingsFile(APP, Prefs(), memory=True)
    got = native(dict(repo_root=str(APP), ops=[]))
    assert got["path"] == str(want.path) and got["data_dir"] == str(want.data_dir)


INITIALS = [None, "{}", "not json", "[1, 2]", json.dumps(dict(volume=0.5, voice_output=False, excluded_frequencies=[351200000, "351206250", True, -5, "x", 351200000.4], mute_frequencies=[351206250],
                                                          solo_frequencies=[], custom="日本語", nested=dict(a=[1, 2.5, None]), z_last=1), ensure_ascii=False),
            json.dumps(dict(volume="0.75", voice_output="yes")), json.dumps(dict(volume=True, voice_output=0)), json.dumps(dict(volume="abc")),
            json.dumps(dict(volume=3.7, voice_output=None)), json.dumps(dict(volume=-1)), json.dumps(dict(volume=0.005)), json.dumps(dict(volume=0.015))]


def file_content(path):
    """The parsed file (or its text when it was never rewritten and is not JSON); None when it does not exist."""
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except ValueError:
        return text


def random_ops(rng, tmp_path, profile):
    freqs = [351200000, 351206250, 351212500, 467000000, 154443750]
    ops = []
    for _ in range(rng.randrange(1, 8)):
        kind = rng.choice(["set_role", "set_role", "clear_role", "update", "configure", "reload"])
        if kind == "set_role":
            ops.append(dict(op=kind, frequencies=rng.sample(freqs, rng.randrange(0, 4)), role=rng.choice(["exclude", "mute", "solo", "priority", "notify"]), enabled=rng.random() < 0.7))
        elif kind == "clear_role":
            ops.append(dict(op=kind, role=rng.choice(["exclude", "mute", "solo", "priority", "notify"])))
        elif kind == "update":
            ops.append(dict(op=kind, changes=rng.choice([dict(volume=0.6), dict(voice_output=True), dict(volume=1.25, extra="ü"), dict(new_key=[1, 2])]), remove=rng.choice([[], ["custom"], ["volume", "missing"]])))
        elif kind == "configure":
            ops.append(dict(op=kind, profile=rng.choice(["", str(profile)]), band=rng.choice(["", "351", "467", "t99_142", "taxi450", "154"])))
        else:
            ops.append(dict(op=kind))
    return ops


def test_operations_leave_the_same_file(tmp_path):
    rng = random.Random(31)
    profile = tmp_path / "p.toml"
    profile.write_text("[sdr]\ndriver = 'rtlsdr'\ncenter_freq = 351331250.0\n[channelizer]\nnum_channels = 97\npfb_num_channels = 128\n"
                       "[reception]\ncodec = 'ralcwi'\n[reception.t99_142]\ncodec = 'tokuder'\n[reception.467]\ncodec = 'ambe2'\n", encoding="utf-8")
    for index in range(160):
        initial = rng.choice(INITIALS)
        ops = random_ops(rng, tmp_path, profile)
        for who in ("python", "native"):
            path = tmp_path / f"{who}{index}" / "audio_settings.json"
            path.parent.mkdir()
            if initial is not None:
                path.write_text(initial, encoding="utf-8")
        python_path, native_path = tmp_path / f"python{index}" / "audio_settings.json", tmp_path / f"native{index}" / "audio_settings.json"
        try:
            want = state_of(run_python(python_path, "data", "", ops))
        except Exception:
            want = None
        got = native(dict(repo_root=str(APP), record_dir="data", record_dir_mode="", path=str(native_path), ops=ops))
        if want is None:
            assert not got["ok"], (initial, ops)
            continue
        assert got["ok"], (initial, ops, got)
        for key in ("values", "keys", "volume", "voice_output", "roles"):
            assert got[key] == want[key], (key, initial, ops, got[key], want[key])
        assert file_content(native_path) == file_content(python_path)
