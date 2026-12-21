# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""処理の一時停止の内訳を測る(処理状況モニタの「内訳」)。

CPU に余裕があっても音切れ・RF の取りこぼしが起きる原因は、平均の負荷ではなく
「ときどき 1〜2 秒止まる」こと(2026-10-11 の音声欠落ログ)。どこで止まるかを見るため、
各 Python プロセスで次を測り、1 秒ごとに状態として送る({"timing": {...}})。

  lag      Python が動けなかった最長時間。20 ms ごとに起きる見張りスレッドの寝過ごし。
           Python の処理は同時に1つしか動かない(GIL)ので、どれかの処理が Python を
           握ったまま長く動く・ガベージコレクション・プロセスごと止まる、のどれでも増える。
  gc       ガベージコレクションの最長時間。
  blocks   名前付きの処理(RF受信部の Python ブロックなど)ごとの、1 回の処理の最長時間・
           合計時間・回数・呼ばれなかった最長の間隔(gap: 上流が止まると増える)。
  extra    プロセス固有の値(プロトコル処理: RF受信部からのフレームの遅れ など)。

環境変数 STD_T98_TIMING=1 のときだけ動く(GUI が処理状況モニタをオンにして受信を始めたとき)。
オフのときは timed() の判定 1 回だけで、スレッドも作らない。
"""
import functools
import gc
import os
import threading
import time

ENABLED = os.environ.get("STD_T98_TIMING", "") == "1"
PROBE_INTERVAL_SEC = 0.02
REPORT_INTERVAL_SEC = 1.0

_lock = threading.Lock()
_blocks = {}      # name -> [calls, busy_sec, max_sec, last_end, max_gap_sec]
_extra = {}       # name -> max value this interval
_lag = [0.0]
_gc = [0.0, None]


def record(name, started, ended):
    with _lock:
        entry = _blocks.get(name)
        if entry is None:
            entry = _blocks[name] = [0, 0.0, 0.0, None, 0.0]
        duration = ended - started
        entry[0] += 1
        entry[1] += duration
        entry[2] = max(entry[2], duration)
        if entry[3] is not None:
            entry[4] = max(entry[4], started - entry[3])
        entry[3] = ended


def timed(name):
    """Decorator for a block's work(): records how long each call took."""
    def wrap(function):
        if not ENABLED:
            return function

        @functools.wraps(function)
        def inner(*args, **kwargs):
            started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                record(name, started, time.perf_counter())
        return inner
    return wrap


def note_max(name, value):
    """Keep the largest ``value`` of this interval (e.g. a frame's delivery delay)."""
    if not ENABLED:
        return
    with _lock:
        if value > _extra.get(name, float("-inf")):
            _extra[name] = value


def snapshot_and_reset():
    with _lock:
        blocks = {name: {"calls": entry[0], "busy_ms": round(entry[1] * 1000, 1),
                         "max_ms": round(entry[2] * 1000, 1), "gap_ms": round(entry[4] * 1000, 1)}
                  for name, entry in _blocks.items()}
        for entry in _blocks.values():
            entry[0], entry[1], entry[2], entry[4] = 0, 0.0, 0.0, 0.0
        extra = {name: round(value, 1) for name, value in _extra.items()}
        _extra.clear()
        lag, _lag[0] = _lag[0], 0.0
        gc_ms, _gc[0] = _gc[0], 0.0
    return {"lag_ms": round(lag * 1000, 1), "gc_ms": round(gc_ms * 1000, 1), "blocks": blocks, "extra": extra}


def _gc_callback(phase, _info):
    now = time.perf_counter()
    if phase == "start":
        _gc[1] = now
    elif _gc[1] is not None:
        _gc[0] = max(_gc[0], now - _gc[1])
        _gc[1] = None


def _probe():
    expected = time.perf_counter() + PROBE_INTERVAL_SEC
    while True:
        time.sleep(PROBE_INTERVAL_SEC)
        now = time.perf_counter()
        late = now - expected
        if late > _lag[0]:
            _lag[0] = late
        expected = now + PROBE_INTERVAL_SEC


def start(publish):
    """Start the probe and a reporter calling ``publish(timing_dict)`` every second.

    ``publish`` runs on the reporter thread; give it its own StatusPublisher."""
    if not ENABLED:
        return False
    gc.callbacks.append(_gc_callback)
    threading.Thread(target=_probe, name="stall-probe", daemon=True).start()

    def report():
        while True:
            time.sleep(REPORT_INTERVAL_SEC)
            try:
                publish(snapshot_and_reset())
            except Exception:   # a monitor must never take the service down
                pass
    threading.Thread(target=report, name="stall-report", daemon=True).start()
    return True


def start_status(source, socket_path=None):
    """start() with a StatusPublisher of its own (payload {"timing": ...})."""
    if not ENABLED:
        return False
    from core.pipeline.runtime_status import StatusPublisher
    from ipc.transport.uds_seqpacket import resolve_status_socket_path
    publisher = StatusPublisher(socket_path or resolve_status_socket_path(), source)
    return start(lambda timing: publisher.publish(payload_dict={"timing": timing}))
