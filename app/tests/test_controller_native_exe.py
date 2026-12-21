# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_native.exe as a process: the ready file, the token handshake, the status and snapshot packets, requests, shutdown and the end with
its parent. The receiver stack is the exe's --fake-stack (no services); what the window reads is compared with the Python controller's idle packets."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

import pytest

import core.ui.controller as controller_module
from core.ui.controller import packet, receive

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_native.exe", NATIVE / "build" / "controller_native.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="controller_native.exe is not built")


def make_distribution(tmp_path):
    root = tmp_path / "dist"
    (root / "app").mkdir(parents=True)
    (root / "config" / "profiles").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "config" / "profiles" / "rtl.toml").write_text("[sdr]\ndriver = 'rtlsdr'\ncenter_freq = 351331250.0\ntuner_gain = 55\n[demod]\nsquelch_threshold = -100\n", encoding="utf-8")
    return root


def launch(root, *extra, parent_pid=None):
    ready = root / "ready.json"
    command = [str(EXE), "--ready-file", str(ready), "--app-root", str(root / "app"), "--fake-stack", *extra]
    if parent_pid:
        command += ["--parent-pid", str(parent_pid)]
    env = dict(os.environ, STD_T98_CUSTOM_BANDS="")
    process = subprocess.Popen(command, env=env, stderr=subprocess.PIPE)
    for _ in range(100):
        if ready.exists():
            break
        time.sleep(0.05)
    assert ready.exists(), process.poll()
    return process, json.loads(ready.read_text(encoding="utf-8"))


def connect(session, token=None):
    sock = socket.create_connection(("127.0.0.1", session["port"]), timeout=3)
    sock.sendall(packet(1, json.dumps(dict(token=session["token"] if token is None else token)).encode()))
    return sock


def read_until(sock, wanted, limit=40):
    seen = []
    for _ in range(limit):
        kind, body = receive(sock)
        seen.append((kind, body))
        if wanted(kind, body):
            return seen
    raise AssertionError("not reached")


def test_the_window_protocol(tmp_path, monkeypatch):
    root = make_distribution(tmp_path)
    process, session = launch(root)
    try:
        assert session["host"] == "127.0.0.1" and session["pid"] == process.pid and len(session["token"]) == 43
        bad = connect(session, "wrong")
        bad.settimeout(3)
        assert bad.recv(1) == b""                                  # a wrong token is dropped
        bad.close()
        sock = connect(session)
        seen = read_until(sock, lambda kind, body: kind == 2)
        status = json.loads(next(body for kind, body in seen if kind == 1))
        assert status["state"] == "stopped" and status["channels"] == 97 or status["channels"] > 0
        sock.sendall(packet(1, json.dumps(dict(action="volume", value=140)).encode()))
        sock.sendall(packet(1, json.dumps(dict(action="start")).encode()))
        seen = read_until(sock, lambda kind, body: kind == 1 and json.loads(body)["state"] == "running")
        running = json.loads(seen[-1][1])
        assert running["volume"] == 140 and running["message"] == "Running (full-stack)."
        sock.sendall(packet(1, json.dumps(dict(action="gain", value=999)).encode()))
        seen = read_until(sock, lambda kind, body: kind == 1 and json.loads(body)["error"] != "")
        assert json.loads(seen[-1][1])["error"] == "Gain is outside 0..113 dB"
        sock.sendall(packet(1, json.dumps(dict(action="stop")).encode()))
        read_until(sock, lambda kind, body: kind == 1 and json.loads(body)["state"] == "stopped")
        sock.close()
        # shutdown the way the window's launcher does: half-close and drain
        with socket.create_connection(("127.0.0.1", session["port"]), timeout=3) as client:
            client.sendall(packet(1, json.dumps(dict(token=session["token"])).encode()))
            client.sendall(packet(1, b'{"action":"shutdown"}'))
            client.shutdown(socket.SHUT_WR)
            while client.recv(65536):
                pass
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()


def test_the_idle_packets_match_the_python_controller(tmp_path, monkeypatch):
    from core.ui.audio_settings import AudioSettingsFile
    from core.ui.controller import Controller, Preferences
    from core.ui.sleep_prevention import SleepInhibitor
    root = make_distribution(tmp_path)
    monkeypatch.setattr(controller_module, "DISTRIBUTION_ROOT", root)
    preferences = Preferences(path=root / "config" / "settings.json")
    preferences.set("profile_path", str(root / "config" / "profiles" / "rtl.toml"))
    preferences.set("band", "467")
    process, session = launch(root)
    try:
        sock = connect(session)
        seen = read_until(sock, lambda kind, body: kind == 2)
        native_snapshot = seen[-1][1]
        native_status = json.loads(next(body for kind, body in seen if kind == 1))
        python = Controller(APP, preferences=preferences, audio=AudioSettingsFile(APP, preferences, path=root / "data" / "audio_settings.json"),
                            profile_directory=root / "config" / "profiles", sleep_inhibitor=SleepInhibitor(supported=False))
        assert native_snapshot == python.snapshot_bytes[5:]
        want = json.loads(python.status_bytes[5:].decode("utf-8"))
        for key in ("state", "profile", "band", "gain", "squelch", "channels", "volume", "roles", "bands", "profiles"):
            assert native_status[key] == want[key], key
        sock.close()
    finally:
        process.kill()


def test_the_controller_ends_with_its_parent(tmp_path):
    root = make_distribution(tmp_path)
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    process, session = launch(root, parent_pid=parent.pid)
    try:
        assert process.poll() is None
        parent.kill()
        parent.wait()
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
        parent.kill()


def test_the_python_follower_serves_the_unported_features(tmp_path):
    """The exe starts the Python follower, relays every request to it and shows its status keys: an audio option changes, a bad one reports the follower's error."""
    from core.ui.audio_options import CHECKS
    repo_root = APP.parent
    created = [path for path in (repo_root / "config" / "settings.json", repo_root / "data" / "audio_settings.json") if not path.exists()]
    ready = tmp_path / "ready.json"
    python = Path(os.environ.get("STD_T98_TEST_PYTHON", r"D:\ai\DCR_Receiver\python\python.exe"))
    if not python.is_file():
        pytest.skip("the distribution's Python is not available")
    process = subprocess.Popen([str(EXE), "--ready-file", str(ready), "--app-root", str(APP), "--fake-stack", "--follower", "--service-python", str(python)],
                               env=dict(os.environ, STD_T98_CUSTOM_BANDS=""), stderr=subprocess.PIPE)
    try:
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        session = json.loads(ready.read_text(encoding="utf-8"))
        sock = connect(session)
        seen = read_until(sock, lambda kind, body: kind == 1 and "audio" in json.loads(body), limit=2000)   # the follower's keys arrive once it is up
        name = CHECKS[0][0]
        before = json.loads(seen[-1][1])["audio"]["checks"][name]
        sock.sendall(packet(1, json.dumps(dict(action="audio_check", name=name, value=not before)).encode()))
        read_until(sock, lambda kind, body: kind == 1 and json.loads(body).get("audio", {}).get("checks", {}).get(name) == (not before), limit=2000)
        sock.sendall(packet(1, json.dumps(dict(action="audio_playback_mode", value="bad")).encode()))
        seen = read_until(sock, lambda kind, body: kind == 1 and json.loads(body)["error"] == "Invalid playback mode", limit=2000)
        sock.sendall(packet(1, json.dumps(dict(action="usage_report", open=False)).encode()))
        seen = read_until(sock, lambda kind, body: kind == 1 and json.loads(body)["error"] == "", limit=2000)    # a closed window's notice is no error
        sock.sendall(packet(1, json.dumps(dict(action="audio_check", name=name, value=before)).encode()))
        sock.close()
        with socket.create_connection(("127.0.0.1", session["port"]), timeout=3) as client:
            client.sendall(packet(1, json.dumps(dict(token=session["token"])).encode()))
            client.sendall(packet(1, b'{"action":"shutdown"}'))
            client.shutdown(socket.SHUT_WR)
            while client.recv(65536):
                pass
        assert process.wait(timeout=30) == 0
    finally:
        if process.poll() is None:
            process.kill()
        for path in created:
            if path.exists():
                path.unlink()


def test_the_usage_monitor_is_native(tmp_path):
    """The 利用監視 window talks to the C++ controller: no follower, so the usage key and its requests are answered here."""
    root = make_distribution(tmp_path)
    (root / "data" / "permit_rules.csv").write_text("csm,uc,key,ch,secret,note,registered\r\nA1,1,,,,テスト,2026-12-01\r\n", encoding="utf-8")
    process, session = launch(root)
    try:
        sock = connect(session)
        status = json.loads(next(body for kind, body in read_until(sock, lambda kind, body: kind == 1) if kind == 1))
        assert status["usage"]["enabled"] is True and status["usage"]["live"] == 0 and status["usage"]["log_dir"] == str(root / "data" / "monitor")

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            seen = read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)
            return json.loads(seen[-1][1])

        rules = ask(dict(action="usage_view", open=True, tab="rules"), lambda s: "rules" in s["usage"])["usage"]["rules"]
        assert [row[:6] for row in rules["rows"]] == [["A1", "1", "", "", "", "テスト"]] and rules["rows"][0][6] == "2026-12-01"
        added = ask(dict(action="usage_view", open=True, tab="calls"), lambda s: "permit" in s["usage"])["usage"]
        assert added["permit"]["rows"] == [] and added["bulk"] is None
        reported = ask(dict(action="usage_report", open=True, preset="今日"), lambda s: "report" in s["usage"])["usage"]["report"]
        assert reported["preset"] == "今日" and reported["name"].startswith("usage_report_") and "交信 0 件" in reported["summary"]
        refused = ask(dict(action="usage_report", open=True, preset="bogus"), lambda s: s["error"] != "")
        assert refused["error"] == "Invalid report period"
        toggled = ask(dict(action="usage", notify=False, cooldown=3), lambda s: s["usage"]["cooldown"] == 3)["usage"]
        assert toggled["notify"] is False
        closed = ask(dict(action="usage_view", open=False), lambda s: "rules" not in s["usage"] and "permit" not in s["usage"])
        assert closed["error"] == ""
        settings = json.loads((root / "config" / "settings.json").read_text(encoding="utf-8"))
        assert str(settings["usage_notify_enabled"]).lower() == "false" and str(settings["usage_alert_cooldown_min"]) == "3"   # preferences are stored as text
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()


def test_the_performance_monitor_is_native(tmp_path):
    """処理状況モニタ: the perf key and request are answered by the C++ controller; the window's process is accepted for the CPU measurement."""
    root = make_distribution(tmp_path)
    process, session = launch(root)
    try:
        sock = connect(session)
        read_until(sock, lambda kind, body: kind == 1)

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            seen = read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)
            return json.loads(seen[-1][1])

        status = ask(dict(action="perf", enabled=True), lambda s: s["perf"]["enabled"] is True)
        assert status["perf"]["notify"] is True and status["perf"]["measuring"] is False and status["perf"]["log_path"].endswith("std-t98-audio-health.log")
        assert ask(dict(action="perf", enabled="x"), lambda s: s["error"] != "")["error"] == "Invalid monitor option"
        assert ask(dict(action="window", pid=-3), lambda s: s["error"] == "Invalid window process")["error"] == "Invalid window process"
        assert ask(dict(action="perf", notify=False), lambda s: s["perf"]["notify"] is False)["error"] == ""
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()


def test_the_gain_monitor_is_native(tmp_path):
    """ゲインの動き: the gain_monitor key and the gain_view request are answered by the C++ controller."""
    root = make_distribution(tmp_path)
    process, session = launch(root)
    try:
        sock = connect(session)
        first = json.loads(next(body for kind, body in read_until(sock, lambda kind, body: kind == 1) if kind == 1))
        assert first["gain_monitor"] is None

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            return json.loads(read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)[-1][1])

        opened = ask(dict(action="gain_view", open=True), lambda s: s["gain_monitor"] is not None)["gain_monitor"]
        assert opened["state"] is None and opened["points"] == [] and opened["limits"]["overload"] == -18.0
        assert ask(dict(action="gain_view", open="x"), lambda s: s["error"] != "")["error"] == "Invalid gain monitor request"
        assert ask(dict(action="gain_view", open=False), lambda s: s["gain_monitor"] is None)["error"] == ""
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()


def test_the_iq_capture_is_native(tmp_path):
    """受信信号の記録: the iq_capture key and its requests (length, trigger) are answered by the C++ controller; no stack: nothing to record."""
    root = make_distribution(tmp_path)
    process, session = launch(root)
    try:
        sock = connect(session)
        first = json.loads(next(body for kind, body in read_until(sock, lambda kind, body: kind == 1) if kind == 1))
        assert first["iq_capture"]["seconds"] == 60 and first["iq_capture"]["can"] is False and first["iq_capture"]["trigger"]["on"] is False

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            return json.loads(read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)[-1][1])

        assert ask(dict(action="iq_capture_seconds", value=90), lambda s: s["iq_capture"]["seconds"] == 90)["error"] == ""
        trigger = ask(dict(action="iq_trigger", on=True, user_codes="3, 1", keep=5), lambda s: s["iq_capture"]["trigger"]["on"])["iq_capture"]["trigger"]
        assert trigger["user_codes"] == "1,3" and trigger["keep"] == 5 and trigger["summary"] == "UC 1, 3"
        assert ask(dict(action="iq_capture"), lambda s: s["error"] != "")["error"] == "ローカル受信で受信を開始してから記録してください。"
        assert ask(dict(action="iq_capture_seconds", value=5), lambda s: s["error"] == "Invalid capture length")["error"] == "Invalid capture length"
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()


def test_the_eye_pattern_is_native(tmp_path):
    """アイパターン: the eye key and the eye request are answered by the C++ controller."""
    root = make_distribution(tmp_path)
    process, session = launch(root)
    try:
        sock = connect(session)
        first = json.loads(next(body for kind, body in read_until(sock, lambda kind, body: kind == 1) if kind == 1))
        assert first["eye"] == {"open": False}

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            return json.loads(read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)[-1][1])

        opened = ask(dict(action="eye", open=True, selection=[0, 1], tile_size="L"), lambda s: s["eye"]["open"])["eye"]
        assert opened["source"] == "stopped" and opened["selection"] == [0, 1] and opened["tile_size"] == "L" and opened["labels"]
        assert ask(dict(action="eye", tile_size="XL"), lambda s: s["error"] != "")["error"] == "Invalid eye pattern setting"
        assert ask(dict(action="eye", selection=[9999]), lambda s: s["error"] == "Invalid eye pattern channels")["error"] == "Invalid eye pattern channels"
        assert ask(dict(action="eye", open=False), lambda s: s["eye"] == {"open": False})["error"] == ""
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()


def test_the_gain_comparison_is_native(tmp_path):
    """ゲイン比較: the gain_compare key and its requests are answered by the C++ controller."""
    root = make_distribution(tmp_path)
    process, session = launch(root)
    try:
        sock = connect(session)
        first = json.loads(next(body for kind, body in read_until(sock, lambda kind, body: kind == 1) if kind == 1))
        assert first["gain_compare"]["running"] is False and first["gain_compare"]["form"]["candidates"] == "自動, 20, 30, 40, 49" and first["gain_compare"]["can_run"] is False

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            return json.loads(read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)[-1][1])

        form = ask(dict(action="gain_compare_form", candidates="自動, 25", dwell_min=2, rounds=1), lambda s: s["gain_compare"]["form"]["dwell_min"] == 2)["gain_compare"]
        assert form["total"] == "2 設定 × 2 分 × 1 周 = 約 4 分"
        assert ask(dict(action="gain_compare_form", rounds=99), lambda s: s["error"] != "")["error"] == "Invalid gain comparison setting"
        assert ask(dict(action="gain_compare_start"), lambda s: s["error"] == "受信を開始してから実行してください。")["error"] == "受信を開始してから実行してください。"
        assert ask(dict(action="gain_compare_use", row=0), lambda s: s["error"] == "表で使う設定の行を選んでください。")["error"] == "表で使う設定の行を選んでください。"
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()


def test_the_tuner_is_native(tmp_path):
    """チューナー: the tuner key and the antenna / frequency requests are answered by the C++ controller and saved in the profile."""
    root = make_distribution(tmp_path)
    profile = root / "config" / "profiles" / "rtl.toml"
    process, session = launch(root)
    try:
        sock = connect(session)
        first = json.loads(next(body for kind, body in read_until(sock, lambda kind, body: kind == 1) if kind == 1))
        assert first["tuner"]["antenna"] == "（機器の既定）" and first["tuner"]["freq_err"] == "" and first["tuner"]["estimate"] == "推定ずれ: 受信中の交信から測定します"

        def ask(request, wanted):
            sock.sendall(packet(1, json.dumps(request).encode()))
            return json.loads(read_until(sock, lambda kind, body: kind == 1 and wanted(json.loads(body)), limit=80)[-1][1])

        assert ask(dict(action="freq_err", value="12"), lambda s: s["error"] != "")["error"] == "プロファイルを選んでから設定してください（機器ごとの値はプロファイルに保存します）。"
        ask(dict(action="profile", value=str(profile)), lambda s: s["profile"] == str(profile))
        tuner = ask(dict(action="freq_err", value=" -250.5 "), lambda s: s["tuner"]["freq_err"] == "-250.5")["tuner"]
        assert "freq_err_offset = -250.5" in profile.read_text(encoding="utf-8")
        assert ask(dict(action="antenna", value="RX"), lambda s: s["tuner"]["antenna"] == "RX")["tuner"]["antennas"] == ["（機器の既定）", "RX"]
        assert ask(dict(action="freq_err", value="x"), lambda s: s["error"] != "")["error"] == "周波数補正は数値（Hz）か空欄にしてください。"
        assert ask(dict(action="demod", weak_demod=True, dual_demod=False), lambda s: s["tuner"]["weak_demod"])["error"] == ""
        sock.sendall(packet(1, json.dumps(dict(action="shutdown")).encode()))
        sock.close()
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
