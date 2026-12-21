# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""core.pipeline.stream_recorder: nothing without the variable; a readable file with it; the controller's hooks."""
import json
from pathlib import Path

from core.pipeline import stream_recorder as recorder
from core.ui.controller import Controller, Preferences
from core.ui.sleep_prevention import SleepInhibitor

ROOT = Path(__file__).resolve().parents[1]


def reset():
    recorder._file, recorder._opened = None, False


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("STD_T98_STREAM_RECORD", raising=False)
    reset()
    recorder.record(recorder.UI_REQUEST, b"{}")
    assert recorder._file is None
    reset()


def test_records_round_trip(tmp_path, monkeypatch):
    path = tmp_path / "stream.bin"
    monkeypatch.setenv("STD_T98_STREAM_RECORD", str(path))
    reset()
    recorder.record(recorder.SERVICE_STATUS, b"\x01\x02\x03")
    recorder.record(recorder.UI_REQUEST, json.dumps({"action": "status"}).encode())
    recorder.record(recorder.UI_SNAPSHOT, b"")
    items = list(recorder.read_records(path))
    assert [(kind, data) for _t, kind, data in items] == [
        (recorder.SERVICE_STATUS, b"\x01\x02\x03"), (recorder.UI_REQUEST, b'{"action": "status"}'), (recorder.UI_SNAPSHOT, b"")]
    assert items[0][0] <= items[1][0] <= items[2][0]
    reset()


def test_controller_records_its_traffic(tmp_path, monkeypatch):
    path = tmp_path / "stream.bin"
    monkeypatch.setenv("STD_T98_STREAM_RECORD", str(path))
    reset()
    controller = Controller(ROOT, preferences=Preferences(memory=True), profile_directory=tmp_path, mock=True,
                            sleep_inhibitor=SleepInhibitor(supported=False))
    controller.enqueue(dict(action="status"))
    controller._apply(dict(action="status"))          # publishes the status
    controller._publish_idle()                        # and a display frame
    kinds = [kind for _t, kind, _d in recorder.read_records(path)]
    assert recorder.UI_REQUEST in kinds and recorder.UI_STATUS in kinds and recorder.UI_SNAPSHOT in kinds
    status = next(data for _t, kind, data in recorder.read_records(path) if kind == recorder.UI_STATUS)
    assert json.loads(status)["state"] == "stopped"
    reset()
