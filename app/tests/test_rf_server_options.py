# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RFデータ配信サーバ(復調済みフレーム配信): 受信部と同じ復調オプションが使える。"""
import socket
from types import SimpleNamespace

import pytest

pytest.importorskip("gnuradio.gr")

import std_t98_rf_server as server_module  # noqa: E402
from core.rf import channel_bank  # noqa: E402


class FakeGraph:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        self.sync_word_corr = SimpleNamespace(transport=SimpleNamespace(close=self._close))

    def _close(self):
        self.closed = True


@pytest.mark.parametrize("weak, c_bank", [(False, False), (True, False), (False, True), (True, True)])
def test_frame_server_passes_the_demodulation_options(monkeypatch, weak, c_bank):
    monkeypatch.setattr(server_module, "test3", lambda **kwargs: FakeGraph(**kwargs))
    monkeypatch.setattr(channel_bank, "available", lambda: True)
    server = object()
    tb = server_module.frame_server_graph("config", server, None, True, weak_demod=weak, c_chanbank=c_bank)
    assert tb.kwargs.get("weak_demod", False) is weak
    assert tb.kwargs.get("c_chanbank", False) is c_bank
    assert tb.closed and tb.sync_word_corr.transport is server   # frames go to the network


def test_without_the_c_library_the_gnu_radio_chains_are_used(monkeypatch, capsys):
    monkeypatch.setattr(server_module, "test3", lambda **kwargs: FakeGraph(**kwargs))
    monkeypatch.setattr(channel_bank, "available", lambda: False)
    tb = server_module.frame_server_graph("config", object(), c_chanbank=True)
    assert "c_chanbank" not in tb.kwargs
    assert "unavailable" in capsys.readouterr().out


def test_the_server_parser_accepts_the_options(monkeypatch):
    seen = {}

    def stop(config, server, replay, correct_iq, **options):
        seen.update(options)
        raise SystemExit(0)

    monkeypatch.setattr(server_module, "frame_server_graph", stop)
    monkeypatch.setenv(server_module.TOKEN_ENV, "options-test-access-key-0123456789")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(SystemExit):
        server_module.main(["--rf-listen", "127.0.0.1", "--rf-port", str(port), "--rf-iq-format", "frames",
                            "--weak-demod", "--c-chanbank"])
    assert seen == {"weak_demod": True, "c_chanbank": True, "ralcwi_frequencies": (), "c_frontend": False}
    seen.clear()
    with pytest.raises(SystemExit):
        server_module.main(["--rf-listen", "127.0.0.1", "--rf-port", str(port), "--rf-iq-format", "frames",
                            "--c-chanbank", "--c-frontend"])
    assert seen["c_chanbank"] is True and seen["c_frontend"] is True


def _watch(values, **limits):
    import threading
    values = iter(values)
    stopped, started = [], []
    stop = threading.Event()

    def progress():
        try:
            return next(values)
        except StopIteration:
            stop.set()
            return None
    server_module.watch_sdr_input(progress, stop, poll=.001, on_started=lambda: started.append(True),
                                  on_stopped=stopped.append, **limits)
    return started, stopped


def test_sdr_watchdog_stops_a_server_whose_sdr_never_delivers(monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(server_module.time, "monotonic", lambda: next(clock))
    started, stopped = _watch([None] * 5 + [0] * 50, start_timeout=30, stall=10)
    assert not started and stopped and "受信が始まらない" in stopped[0]


def test_sdr_watchdog_stops_when_samples_stall_after_starting(monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(server_module.time, "monotonic", lambda: next(clock))
    started, stopped = _watch([0, 100, 200, 300] + [300] * 30, start_timeout=30, stall=10)
    assert started == [True] and stopped and "10秒間受信なし" in stopped[0]


def test_sdr_watchdog_stays_quiet_while_samples_flow(monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(server_module.time, "monotonic", lambda: next(clock))
    started, stopped = _watch(list(range(0, 5000, 100)), start_timeout=30, stall=10)
    assert started == [True] and not stopped


def test_the_server_keeps_ralcwi_channels_on_standard_demodulation(monkeypatch):
    monkeypatch.setattr(server_module, "test3", lambda **kwargs: FakeGraph(**kwargs))
    tb = server_module.frame_server_graph("config", object(), weak_demod=True, ralcwi_frequencies=(351287500.0,))
    assert tb.kwargs["ralcwi_frequencies"] == (351287500.0,) and tb.kwargs["weak_demod"] is True
    seen = {}

    def stop(config, server, replay, correct_iq, **options):
        seen.update(options)
        raise SystemExit(0)

    monkeypatch.setattr(server_module, "frame_server_graph", stop)
    monkeypatch.setenv(server_module.TOKEN_ENV, "options-test-access-key-0123456789")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(SystemExit):
        server_module.main(["--rf-listen", "127.0.0.1", "--rf-port", str(port), "--rf-iq-format", "frames",
                            "--weak-demod", "--ralcwi-frequencies", "351287500,351293750"])
    assert seen["ralcwi_frequencies"] == (351287500.0, 351293750.0)
