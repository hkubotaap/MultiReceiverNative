# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Resolve a fully native stack without any interpreter; keep legacy checks when needed."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import random
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
EXE = APP.parent / "native_ui/build/controller_specs.exe"
pytestmark = pytest.mark.skipif(not EXE.is_file(), reason="controller_specs not built")


@pytest.fixture
def installation(tmp_path):
    app = tmp_path / "app"
    programs = [app / "core/native/protocol_test.exe", app / "core/rf/chanbank/rf_backend.exe",
                tmp_path / "native_ui/bin/audio_service_native.exe", tmp_path / "native_ui/bin/rfplan_plan.exe"]
    for path in programs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"Not executed: plan resolution only")
    (app / "core/native/protocol_service.json").write_text(json.dumps(dict(
        abi=1, library=programs[0].name, sha256=hashlib.sha256(programs[0].read_bytes()).hexdigest())))
    return app


def resolve(app, environment=None, **options):
    env = {**os.environ, "PATH": "", "STD_T98_AUDIO_NATIVE": "1", "STD_T98_PROTOCOL_NATIVE": "1",
           "STD_T98_RF_PROGRAM": "1", "STD_T98_RF_PLANNER": "native", **(environment or {})}
    request = dict(options=dict(repo_root=str(app), service_python=str(app / "missing-python.exe"),
                                backend_python=str(app / "missing-python.exe"), no_secret=True, **options))
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode(), capture_output=True, env=env, timeout=15)
    return json.loads(result.stdout)


@pytest.mark.parametrize("options", [dict(), dict(services_only=True), dict(rf_mode="client", rf_token="0123456789abcdef"),
                                    dict(rf_mode="server", rf_token="0123456789abcdef")])
def test_native_installation_resolves_with_no_python(installation, options):
    result = resolve(installation, **options)
    assert "error" not in result, result
    assert result["processes"]
    assert all(p["native"] for p in result["processes"] if p["name"] != "backend")


@pytest.mark.parametrize("flag", ["--rf-serve"])
def test_special_rf_paths_still_require_python(installation, flag):
    result = resolve(installation, backend_args=[flag, "example"])
    assert "Python interpreter for RF backend" in result["error"]


def test_python_planner_opt_in_keeps_dependency_checks(installation):
    assert "RF backend" in resolve(installation, {"STD_T98_RF_PLANNER": "python"})["error"]


def test_native_replay_plan_does_not_require_python(installation):
    assert "error" not in resolve(installation, backend_args=["--replay", "capture.cf32", "--c-frontend", "--c-chanbank"])


def test_python_protocol_opt_in_keeps_dependency_checks(installation):
    assert "protocol/audio services" in resolve(installation, {"STD_T98_PROTOCOL_NATIVE": "0"})["error"]


def test_missing_native_audio_keeps_dependency_checks(installation):
    (installation.parent / "native_ui/bin/audio_service_native.exe").unlink()
    assert "protocol/audio services" in resolve(installation)["error"]


def test_corrupt_protocol_hash_keeps_dependency_checks(installation):
    (installation / "core/native/protocol_test.exe").write_bytes(b"changed")
    assert "protocol/audio services" in resolve(installation)["error"]


def test_services_only_does_not_probe_a_missing_rf_runtime(installation):
    (installation / "core/rf/chanbank/rf_backend.exe").unlink()
    assert "error" not in resolve(installation, services_only=True)


def test_radio_helper_json_remains_utf8_on_a_cp932_desktop(tmp_path, monkeypatch):
    from test_controller_app import make_files, native, DETECT, VOCODERS
    root = make_files(tmp_path, "radio_utf8", random.Random(1))
    monkeypatch.setenv("PYTHONIOENCODING", "cp932")
    reply = native(dict(app_root=str(APP), distribution_root=str(root),
                        profile_directory=str(root / "config/profiles"), settings_path=str(root / "config/settings.json"),
                        audio_path=str(root / "data/audio_settings.json"),
                        detect=DETECT, vocoders=VOCODERS,
                        radio=dict(command=[sys.executable, str(APP / "tools/radio_bench_service.py")],
                                   environment={"STD_T98_RADIO_FAKE_SD": str(APP / "tests/radio_fake_sd.py")}),
                        requests=[dict(action="radio_bench_refresh")]))
    assert reply["ok"], reply
    state = reply["initial"][-1]["status"]["radio_bench"]
    assert state["open"] and state["inputs"] and state["texts"]

@pytest.mark.parametrize("args", [["--dual-demod"],["--weak-demod"],["--diversity-config","second.toml"]])
def test_native_multipath_does_not_require_python(installation,args):
    assert "error" not in resolve(installation,backend_args=args)
