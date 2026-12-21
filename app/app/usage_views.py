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
"""利用監視の「受信品質」「通話の頭」タブの集計（画面なし）。

Qt の利用監視ウインドウ（app/usage_monitor_window.py）とネイティブ版の管理サービス
（core/ui/controller.py）が同じ絞り込み・選択・グラフの軸の決め方を使う。
"""
import time

import numpy as np

from app.station_quality import point_metric

TREND_CALLS = 5          # the level trend line is the mean of the last this many calls
METRIC_LABELS = {"loss": "欠落率", "fec": "音声FEC信頼不可率", "valid": "音声有効率", "crc": "SACCH CRC参考"}
QUALITY_RANGE_DAYS = (1, 7, 30)


def no_csm(point):
    """A QualityPoint logged without a CSM (only in the per-channel view)."""
    return len(point) > 13 and point[13] is None


# --- the quality chart's axes (QualityChart) -------------------------------------------------
def first_call(points, metric, measured_only=False):
    """Start of the earliest measured call in ``points`` (else of any call, unless ``measured_only``), or None."""
    measured = [point[0] for point in points if point[1] is not None or point_metric(point, metric) is not None]
    return min(measured or ([] if measured_only else [point[0] for point in points]), default=None)


def level_top(points):
    """Top of the level (dB) axis for ``points``: at least 40, 5 dB above the highest call."""
    return max(40.0, max((point[1] for point in points if point[1] is not None), default=0) + 5)


def shared_level_top(point_lists):
    """One level axis top for several stations: 5 dB above the 99th percentile of all their
    calls (at least 40), so a single very strong call does not flatten everyone else."""
    levels = [point[1] for points in point_lists for point in points if point[1] is not None]
    return max(40.0, float(np.percentile(levels, 99)) + 5) if levels else None


def chart_axis(points, since, until, metric, first=None, top=None):
    """(since, until, top) as QualityChart.set_points fits them: from ``first`` (shared) or the
    station's own first measured call, so a few hours in a 7-day range are not squeezed to the edge."""
    top = level_top(points) if top is None else top
    first = first_call(points, metric) if first is None else first
    if first is not None:
        since = max(since, first - max(60.0, (until - first) * 0.05))
    return since, max(until, since + 1), top


# --- the station list (UsageMonitorWindow quality tab) ---------------------------------------
def station_measured(station):
    return bool(station.measured_calls or station.level_db is not None or station.crc_percent is not None)


def station_matches(station, terms, min_calls=0, measured_only=False, by_channel=False, aliases=None):
    """Whether ``station`` passes the filter: any search term in its CSM/alias (or, per channel,
    the CSMs heard on it) or in a channel label it used; at least ``min_calls``; measured."""
    aliases = aliases or {}
    if station.calls < min_calls:
        return False
    if measured_only and not station_measured(station):
        return False
    if not terms:
        return True
    if by_channel:
        csms = {point[13] for point in station.points if len(point) > 13 and point[13]}
        texts = [csm.lower() for csm in csms] + [aliases.get(csm, "").lower() for csm in csms]
    else:
        texts = [station.csm.lower(), aliases.get(station.csm, "").lower()]
    labels = {(point[3] or "").lower() for point in station.points}
    labels |= {label.replace(" ", "") for label in labels}   # "ch18" also finds "CH 18"
    return any(term in text for term in terms for text in texts) or any(term in label for term in terms for label in labels)


def default_selection(shown, selected):
    """Keep ``selected`` if it is listed, else the most recent listed station with measurements."""
    if selected in {station.csm for station in shown}:
        return selected
    measured = [station for station in shown if station_measured(station)] or shown
    return max(measured, key=lambda s: s.last or 0).csm if measured else None


def _round(value, digits=1):
    return None if value is None else round(value, digits)


def quality_view(stations, aliases, *, days, by_channel, metric, terms, min_calls, measured_only,
                 shared_axis, shared_level, selected, now=None):
    """Rows, the selection and the selected station's chart for the 受信品質 tab."""
    now = time.time() if now is None else now
    ordered = sorted(stations.values(), key=lambda s: -(s.last or 0))
    shown = [s for s in ordered if station_matches(s, terms, min_calls, measured_only, by_channel, aliases)]
    selected = default_selection(shown, selected)
    rows = []
    for station in shown:
        second = sum(map(no_csm, station.points)) if by_channel else aliases.get(station.csm, "")
        rows.append([station.csm, second, station.calls, _round(station.level_db), _round(station.loss_percent),
                     station.max_gap_ms, _round(station.fec_percent), _round(station.valid_percent),
                     station.measured_calls, _round(station.crc_percent, 0),
                     time.strftime("%m/%d %H:%M", time.localtime(station.last)), station.last or 0])
    result = dict(rows=rows, total=len(stations), selected=selected, chart=None)
    station = stations.get(selected) if selected else None
    since, until = now - days * 86400, now
    if station is None:
        result["chart"] = dict(title="", since=since, until=until, top=40.0, points=[])
        return result
    alias = aliases.get(selected, "")
    value = {"loss": station.loss_percent, "fec": station.fec_percent, "valid": station.valid_percent,
             "crc": station.crc_percent}[metric]
    level = station.level_db
    heading = (f"{selected} · {station.calls}交信（CSM不明 {sum(map(no_csm, station.points))}）· " if by_channel else
               f"CSM {selected}{f'（{alias}）' if alias else ''} · {station.calls}交信 · ")
    title = (heading + f"平均レベル {'—' if level is None else f'{level:.1f} dB'} · "
             f"{METRIC_LABELS[metric]} {'—' if value is None else f'{value:.1f}%'}")
    first = top = None
    if shared_level:
        top = shared_level_top(other.points for other in shown)
    if shared_axis:
        for measured_only_first in (True, False):
            firsts = [first_call(other.points, metric, measured_only_first) for other in shown]
            first = min((moment for moment in firsts if moment is not None), default=None)
            if first is not None:
                break
    since, until, top = chart_axis(station.points, since, until, metric, first, top)
    result["chart"] = dict(title=title, since=since, until=until, top=top,
                           points=[[point[0], _round(point[1]), _round(point_metric(point, metric)), no_csm(point)]
                                   for point in station.points])
    return result


# --- 通話の頭 (sync bursts) ----------------------------------------------------------------
def sync_view(data_dir, days, now=None):
    """Summary line and per-frequency rows of the 通話の頭 tab (UsageMonitorWindow._render_sync)."""
    from core.analysis import sync_bursts
    from core.rf.channel_plan import PLAN_BY_FREQUENCY
    now = time.time() if now is None else now
    since = now - days * 86400
    overall, by_frequency, mid = sync_bursts.summarize(sync_bursts.read_since(data_dir, since))
    total = sum(overall.values())

    def share(counter, kind, count):
        return f"{counter[kind]}（{100 * counter[kind] / count:.0f}%）" if count else "—"

    if not total:
        summary = "まだ記録がありません。受信機を更新後に録音された通話から集計します。"
    else:
        parts = "・".join(f"{sync_bursts.LABELS[k]} {share(overall, k, total)}" for k in sync_bursts.KINDS)
        summary = (f"録音 {total} 件: {parts}"
                   f"\n通話の途中にも同期バーストがあった録音 {mid['calls']} 件（うちCSM取得 {mid['csm']} 件）")
    rows = []
    for frequency, counter in sorted(by_frequency.items(), key=lambda item: -sum(item[1].values())):
        count = sum(counter.values())
        info = PLAN_BY_FREQUENCY.get(int(frequency))
        rows.append(dict(label=info.label if info is not None else "—", frequency=f"{frequency / 1e6:.5f}", count=count,
                         cells=[share(counter, kind, count) for kind in sync_bursts.KINDS],
                         shares=[counter[kind] / count for kind in sync_bursts.KINDS]))
    return dict(summary=summary, rows=rows, kinds=[sync_bursts.LABELS[k] for k in sync_bursts.KINDS])
