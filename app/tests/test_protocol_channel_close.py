# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""プロトコル処理: 0.5 秒フレームの来ない ch は、他の ch のフレームが続いていても閉じる。

2026-10-12: 閉じる判定がフレームの来なかったポーリング周期にしか走らず、
フレームを 50 ms ごとに送る C チャネル処理では、雑音で 1 度同期しただけの ch が
何分も「受信中」のまま残った（ウォーターフォールに赤の砂時計・灰色の C が並んだ）。
"""
from core.pipeline.multi_channel_dashboard import ChannelContext
from std_t98_multi_protocol_service import CHANNEL_CLOSE_TIMEOUT, _close_idle_channels


class Recorder:
    def __init__(self):
        self.sent = []

    def publish(self, channel_id=None, payload_dict=None):
        self.sent.append((channel_id, payload_dict["rx_status"]))


def _open(last_update):
    channel = ChannelContext()
    channel.rx_status = "OPEN"
    channel.audio_status = "Sync Burst"
    channel.last_update = last_update
    return channel


def test_a_stale_channel_closes_while_another_keeps_receiving():
    now = 1000.0
    channels = {7: _open(now - CHANNEL_CLOSE_TIMEOUT - 0.1),   # one stray sync, then nothing
                40: _open(now)}                                # a busy station
    publisher = Recorder()
    assert _close_idle_channels(channels, now, publisher)
    assert channels[7].rx_status == "CLOSE" and channels[7].audio_status == "Idle"
    assert channels[40].rx_status == "OPEN"
    assert publisher.sent == [(7, "CLOSE")]


def test_nothing_to_close():
    now = 50.0
    channels = {3: _open(now - CHANNEL_CLOSE_TIMEOUT / 2)}
    assert not _close_idle_channels(channels, now, Recorder())
    assert channels[3].rx_status == "OPEN"
