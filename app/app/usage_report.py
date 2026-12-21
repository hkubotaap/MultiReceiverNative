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
"""利用監視のレポート: 期間内の交信を無線機(CSM)ごとにまとめ、CSV か印刷用 HTML に書き出す。

元データは日ごとのログ monitor/usage_YYYY-MM-DD.csv。判定は記録した時点のもの(後から許可設定を
変えても書き換えない)。許可設定にあって期間内に交信のなかった無線機も「交信なし」として載せる。
"""
import csv
import html
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.usage_monitor import DATA_LABEL, LOG_MIN_FIELDS, parse_log_stamp

LABEL_ORDER = ("適合", "違反", "未登録", "未確定", "CSM不明")
ALERT_LABELS = ("違反", "未登録")


@dataclass
class LoggedCall:
    started: float
    seconds: float
    channel: str
    mhz: str
    csm: str
    alias: str
    uc: str
    secret: str
    key: str
    verdict: str          # 「適合」「違反」… ログに書いた表示名
    reasons: str
    data: bool


@dataclass
class StationReport:
    csm: str
    alias: str = ""
    note: str = ""
    registered: bool = False
    calls: int = 0
    seconds: float = 0.0
    data_calls: int = 0
    verdicts: Counter = field(default_factory=Counter)
    channels: Counter = field(default_factory=Counter)
    user_codes: Counter = field(default_factory=Counter)
    first: float | None = None
    last: float | None = None

    @property
    def alerts(self):
        return sum(self.verdicts[label] for label in ALERT_LABELS)


# path -> (size, mtime_ns, 交信): 期間や画面を変えるたびに日ごとのログを読み直さない。
# 過去の日のログは変わらず、今日のログは伸びたら(サイズ・更新時刻が変われば)読み直す。
_log_cache = {}


def _read_log(path):
    try:
        stat = path.stat()
    except OSError:
        _log_cache.pop(path, None)
        return []
    cached = _log_cache.get(path)
    if cached and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
        return cached[2]
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except OSError:
        return []
    calls = []
    for row in rows[1:]:
        if len(row) < LOG_MIN_FIELDS:
            continue
        try:
            started = parse_log_stamp(row[0])
            seconds = float(row[1])
        except ValueError:
            continue
        calls.append(LoggedCall(started, seconds, row[2], row[3], row[4], row[5], row[6], row[7], row[8],
                                row[9], row[10], len(row) > LOG_MIN_FIELDS and row[LOG_MIN_FIELDS] == DATA_LABEL))
    _log_cache[path] = (stat.st_size, stat.st_mtime_ns, calls)
    return calls


def read_logged_calls(log_dir, since, until):
    """[since, until) に始まった交信(古い順)。読めない行は飛ばす。"""
    calls = []
    day = since - 86400
    seen = set()
    while day < until + 86400:
        path = Path(log_dir) / f"usage_{time.strftime('%Y-%m-%d', time.localtime(day))}.csv"
        day += 86400
        if path in seen:
            continue
        seen.add(path)
        calls.extend(call for call in _read_log(path) if since <= call.started < until)
    calls.sort(key=lambda call: call.started)
    return calls


def build_report(calls, rules=(), aliases=None):
    """CSM ごとの StationReport(登録あり→交信の多い順)と、CSM不明の交信数。"""
    aliases = aliases or {}
    stations = {}
    for rule in rules:
        station = stations.setdefault(rule.csm, StationReport(rule.csm, aliases.get(rule.csm, "")))
        station.registered = True
        if rule.note and rule.note not in station.note.split(" / "):
            station.note = f"{station.note} / {rule.note}" if station.note else rule.note
    unknown = 0
    for call in calls:
        if not call.csm:
            unknown += 1
            continue
        station = stations.setdefault(call.csm, StationReport(call.csm, aliases.get(call.csm, "")))
        station.alias = station.alias or call.alias
        station.calls += 1
        station.seconds += call.seconds
        station.data_calls += call.data
        station.verdicts[call.verdict] += 1
        station.channels[call.channel] += 1
        if call.uc:
            station.user_codes[call.uc] += 1
        station.first = call.started if station.first is None else min(station.first, call.started)
        station.last = call.started if station.last is None else max(station.last, call.started)
    ordered = sorted(stations.values(), key=lambda s: (-s.alerts, not s.registered, -s.calls, s.csm))
    return ordered, unknown


def _clock(t):
    return "" if t is None else time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _top(counter, limit=6):
    items = [f"{key}({count})" for key, count in counter.most_common(limit)]
    if len(counter) > limit:
        items.append(f"ほか{len(counter) - limit}")
    return " ".join(items)


PRESETS = ("今日", "昨日", "直近7日", "今月", "先月", "期間を指定")


def preset_dates(name, today=None):
    """プリセット名 → (開始日, 終了日) の datetime.date(両端を含む)。"""
    import datetime
    today = today or datetime.date.today()
    if name == "昨日":
        day = today - datetime.timedelta(days=1)
        return day, day
    if name == "直近7日":
        return today - datetime.timedelta(days=6), today
    if name == "今月":
        return today.replace(day=1), today
    if name == "先月":
        first = today.replace(day=1)
        last = first - datetime.timedelta(days=1)
        return last.replace(day=1), last
    return today, today


def day_range(first, last):
    """両端を含む datetime.date → ローカル時刻の [since, until)。"""
    first, last = sorted((first, last))
    since = time.mktime((first.year, first.month, first.day, 0, 0, 0, 0, 0, -1))
    until = time.mktime((last.year, last.month, last.day, 0, 0, 0, 0, 0, -1)) + 86400
    return since, until


def report_summary(since, until, calls, stations, unknown):
    """The dialog's one-line summary of what will be written."""
    alerts = sum(1 for call in calls if call.verdict in ALERT_LABELS)
    used = sum(1 for station in stations if station.calls)
    return (f"{period_text(since, until)}: 交信 {len(calls) - unknown} 件・無線機 {used} 台・"
            f"違反／未登録 {alerts} 件" + (f"・CSM不明 {unknown} 件" if unknown else ""))


def period_text(since, until):
    last = until - 1
    if time.strftime("%Y-%m-%d", time.localtime(since)) == time.strftime("%Y-%m-%d", time.localtime(last)):
        return time.strftime("%Y-%m-%d", time.localtime(since))
    return f"{time.strftime('%Y-%m-%d', time.localtime(since))} ～ {time.strftime('%Y-%m-%d', time.localtime(last))}"


STATION_HEADER = ("CSM", "別名", "許可設定", "メモ", "交信", "通話時間(分)", "データ", *LABEL_ORDER[:-1],
                  "使ったch", "UC", "最初", "最後")


def station_row(station):
    return (station.csm, station.alias, "登録" if station.registered else "未登録", station.note,
            station.calls, f"{station.seconds / 60:.1f}", station.data_calls,
            *(station.verdicts[label] for label in LABEL_ORDER[:-1]),
            _top(station.channels), _top(station.user_codes), _clock(station.first), _clock(station.last))


def write_csv(path, since, until, calls, stations, unknown):
    """1枚目: 無線機ごとの集計、続けて違反・未登録の交信の明細。Excel で開けるよう BOM 付き。"""
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("利用監視レポート", period_text(since, until), f"交信 {len(calls)}", f"CSM不明 {unknown}"))
        writer.writerow(STATION_HEADER)
        for station in stations:
            writer.writerow(station_row(station))
        writer.writerow(())
        writer.writerow(("違反・未登録の交信",))
        writer.writerow(("開始", "秒", "ch", "MHz", "CSM", "別名", "UC", "秘話", "秘話番号", "判定", "理由"))
        for call in calls:
            if call.verdict in ALERT_LABELS:
                writer.writerow((_clock(call.started), f"{call.seconds:.1f}", call.channel, call.mhz, call.csm,
                                 call.alias, call.uc, call.secret, call.key, call.verdict, call.reasons))
    return path


_STYLE = """
body { font-family: 'Yu Gothic UI', 'Meiryo', sans-serif; margin: 24px; color: #222; }
h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 16px; margin: 24px 0 8px; }
.meta { color: #555; margin-bottom: 12px; }
.cards { display: flex; gap: 12px; flex-wrap: wrap; margin: 8px 0 4px; }
.card { border: 1px solid #ccc; border-radius: 6px; padding: 8px 14px; min-width: 90px; }
.card b { display: block; font-size: 20px; } .card.alert b { color: #c0392b; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th, td { border: 1px solid #ccc; padding: 3px 6px; text-align: left; vertical-align: top; }
th { background: #f0f0f0; white-space: nowrap; } td.n { text-align: right; } tr.alert td { background: #fdecea; }
tr.idle td { color: #888; } @media print { body { margin: 8mm; } .noprint { display: none; } }
"""


def write_html(path, since, until, calls, stations, unknown):
    e = html.escape
    counts = Counter(call.verdict for call in calls)
    used = [s for s in stations if s.calls]
    idle = [s for s in stations if not s.calls]
    cards = [("交信（CSM判明）", len(calls) - unknown, False), ("無線機", len(used), False),
             *((label, counts[label], label in ALERT_LABELS) for label in LABEL_ORDER),
             ("通話時間(時間)", f"{sum(c.seconds for c in calls if c.csm) / 3600:.1f}", False)]
    out = ["<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>",
           f"<title>利用監視レポート {e(period_text(since, until))}</title><style>{_STYLE}</style></head><body>",
           f"<h1>利用監視レポート</h1><div class='meta'>期間: {e(period_text(since, until))}　"
           f"作成: {e(time.strftime('%Y-%m-%d %H:%M'))}　"
           "判定は記録した時点の許可設定によるものです。</div><div class='cards'>"]
    out += [f"<div class='card{' alert' if alert else ''}'>{e(label)}<b>{e(str(value))}</b></div>"
            for label, value, alert in cards]
    out.append("</div><h2>無線機ごと</h2><table><tr>")
    out += [f"<th>{e(name)}</th>" for name in STATION_HEADER]
    out.append("</tr>")
    for station in used + idle:
        cls = "alert" if station.alerts else "idle" if not station.calls else ""
        row = station_row(station)
        out.append(f"<tr class='{cls}'>" + "".join(
            f"<td class='n'>{e(str(v))}</td>" if isinstance(v, int) or (isinstance(v, str) and v.replace('.', '', 1).isdigit())
            else f"<td>{e(str(v))}</td>" for v in row) + "</tr>")
    out.append("</table>")
    if idle:
        out.append(f"<div class='meta'>灰色の {len(idle)} 台は許可設定にあり、期間内に交信がなかった無線機です。</div>")
    alerts = [call for call in calls if call.verdict in ALERT_LABELS]
    out.append(f"<h2>違反・未登録の交信（{len(alerts)}件）</h2>")
    if alerts:
        out.append("<table><tr>" + "".join(f"<th>{e(h)}</th>" for h in
                   ("開始", "秒", "ch", "CSM", "別名", "UC", "秘話", "秘話番号", "判定", "理由")) + "</tr>")
        for call in alerts:
            out.append("<tr class='alert'>" + "".join(f"<td>{e(str(v))}</td>" for v in (
                _clock(call.started), f"{call.seconds:.1f}", call.channel, call.csm, call.alias, call.uc,
                call.secret, call.key, call.verdict, call.reasons)) + "</tr>")
        out.append("</table>")
    else:
        out.append("<div class='meta'>ありません。</div>")
    if unknown:
        out.append(f"<div class='meta'>CSM を読み取れなかった交信 {unknown} 件は、無線機ごとの集計に含めていません。</div>")
    out.append("</body></html>")
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return path
