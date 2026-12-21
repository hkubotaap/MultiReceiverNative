# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""MultiReceiver Native launcher: a second start asks before ending the first."""
import importlib.util
from pathlib import Path

import pytest

from core.pipeline.sdr_holders import Holder, Proc

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "run_native_receiver.py"


@pytest.fixture
def launcher(monkeypatch):
    spec = importlib.util.spec_from_file_location("run_native_receiver_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.os, "name", "nt")
    return module


def previous():
    root = Proc(10, 1, "pythonw.exe", "pythonw.exe tools/run_native_receiver.py", 100.0)
    return [Holder(root, [root], "MultiReceiver Native", "起動済みの受信ウィンドウ")]


def test_no_previous_instance_starts_without_asking(launcher, monkeypatch):
    monkeypatch.setattr("core.pipeline.sdr_holders.find_native_instances", lambda: [])
    monkeypatch.setattr(launcher, "message_box", lambda *a: pytest.fail("asked although nothing is running"))
    assert launcher.resolve_previous_instances() is True


@pytest.mark.parametrize('answer, starts', [(7, True), (2, False)])  # No / Cancel
def test_declining_or_cancelling_keeps_the_running_instance(launcher, monkeypatch, answer, starts):
    monkeypatch.setattr("core.pipeline.sdr_holders.find_native_instances", previous)
    asked = []
    monkeypatch.setattr(launcher, "message_box", lambda text, flags: asked.append(text) or answer)
    monkeypatch.setattr(launcher, "stop_previous", lambda holders: pytest.fail("stopped without consent"))
    assert launcher.resolve_previous_instances() is starts
    assert "PID 10" in asked[0]


def test_accepting_stops_the_previous_instance_then_starts(launcher, monkeypatch):
    monkeypatch.setattr("core.pipeline.sdr_holders.find_native_instances", previous)
    monkeypatch.setattr(launcher, "message_box", lambda text, flags: launcher.IDYES)
    stopped = []
    monkeypatch.setattr(launcher, "stop_previous", lambda holders: stopped.append(holders) or [])
    assert launcher.resolve_previous_instances() is True
    assert stopped


def test_an_instance_that_cannot_be_ended_cancels_this_start(launcher, monkeypatch):
    monkeypatch.setattr("core.pipeline.sdr_holders.find_native_instances", previous)
    boxes = []
    monkeypatch.setattr(launcher, "message_box", lambda text, flags: boxes.append(text) or launcher.IDYES)
    monkeypatch.setattr(launcher, "stop_previous", lambda holders: holders)
    assert launcher.resolve_previous_instances() is False
    assert len(boxes) == 2 and "終了できませんでした" in boxes[1]
