"""core.ui.watch_logic.NativeReport (C) against app/usage_report.py (Python): summary, CSV and HTML files."""
import csv
import glob
import random
import re
import time
from pathlib import Path

import pytest

from app import usage_monitor as um, usage_report
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.report_available(), reason="protocol_core has no usage-report functions")

LABELS = ["3R CH15", "CH 07", "3T CH71", "指令 CH3", "R15", "CH1"]
CSMS = [None, "", "A1", "B2", "C3", "日本局", "AB12", "7", "x&y<z>"]
VERDICTS = [um.OK, um.OK, um.OK, um.VIOLATION, um.UNREGISTERED, um.UNVERIFIED, um.NO_CSM]


def write_logs(folder, rng, now, days=6):
    folder.mkdir(parents=True, exist_ok=True)
    for back in range(days):
        moment = now - back * 86400
        path = folder / f"usage_{time.strftime('%Y-%m-%d', time.localtime(moment))}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(um.LOG_HEADER)
            for _ in range(rng.randrange(10, 80)):
                call = um.CallRecord(1, rng.choice(LABELS), rng.choice((351.2e6, 351.3e6, 142.9e6)),
                                     moment - rng.randrange(0, 80000), 0.0, rng.choice(CSMS),
                                     rng.choice((None, 5, 98, 120)), rng.choice((None, True, False)), None,
                                     verdict=rng.choice(VERDICTS), reasons=rng.choice(((), ("UC不一致",), ("ch不一致", "秘話未確定"))),
                                     data=rng.random() < .1)
                call.last_open = call.started + rng.choice((1.0, 20.5, 63.2, 600.0))
                row = list(um.reference.call_log_row(call, call.started, {rng.choice(("A1", "B2")): "受付 <1>"}))
                if rng.random() < .1:
                    row = row[:rng.choice((11, 12))]
                writer.writerow(row)


class Rule:
    def __init__(self, csm, note):
        self.csm, self.note = csm, note


def python_report(folder, since, until, rules, aliases):
    calls = usage_report.read_logged_calls(folder, since, until)
    stations, unknown = usage_report.build_report(calls, rules, aliases)
    return calls, stations, unknown


STAMP = re.compile(r"作成: \d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def test_random_logs_match(tmp_path):
    rng = random.Random(61)
    now = time.time()
    folder = tmp_path / "monitor"
    write_logs(folder, rng, now)
    for trial in range(40):
        first = now - rng.choice((0, 1, 2, 5)) * 86400
        since, until = usage_report.day_range(*(time.localtime(first)[:3] and (
            __import__("datetime").date.fromtimestamp(first - rng.choice((0, 86400, 3 * 86400))),
            __import__("datetime").date.fromtimestamp(first))))
        rules = [Rule(rng.choice(("A1", "B2", "C3", "ZZ9", "日本局")), rng.choice(("", "施設A", "施設 B", "x"))) for _ in range(rng.randrange(0, 6))]
        aliases = rng.choice(({}, {"A1": "受付", "B2": "倉庫", "日本局": "本社"}))
        calls, stations, unknown = python_report(folder, since, until, rules, aliases)
        mine = native.NativeReport(folder, since, until, rules, aliases)
        assert mine.summary() == usage_report.report_summary(since, until, calls, stations, unknown)
        ref_csv, my_csv = tmp_path / f"r{trial}.csv", tmp_path / f"m{trial}.csv"
        usage_report.write_csv(ref_csv, since, until, calls, stations, unknown)
        mine.write_csv(my_csv)
        assert my_csv.read_bytes() == ref_csv.read_bytes()
        ref_html, my_html = tmp_path / f"r{trial}.html", tmp_path / f"m{trial}.html"
        usage_report.write_html(ref_html, since, until, calls, stations, unknown)
        mine.write_html(my_html)
        want = STAMP.sub("作成: X", ref_html.read_bytes().decode("utf-8"))
        got = STAMP.sub("作成: X", my_html.read_bytes().decode("utf-8"))
        assert got == want


@pytest.mark.skipif(not glob.glob(r"D:\ai\DCR_Receiver\data\monitor\usage_*.csv"), reason="no real logs here")
def test_real_logs_match(tmp_path):
    import datetime
    import shutil
    folder = tmp_path / "monitor"   # a snapshot: the receiver may be appending to today's log while this runs
    folder.mkdir()
    for name in glob.glob(r"D:\ai\DCR_Receiver\data\monitor\usage_*.csv"):
        shutil.copyfile(name, folder / Path(name).name)
    newest = Path(max(glob.glob(str(folder / "usage_*.csv")))).stem[6:]
    last = datetime.date.fromisoformat(newest)
    since, until = usage_report.day_range(last - datetime.timedelta(days=29), last)
    calls, stations, unknown = python_report(folder, since, until, [], {})
    mine = native.NativeReport(folder, since, until, [], {})
    assert mine.summary() == usage_report.report_summary(since, until, calls, stations, unknown)
    usage_report.write_csv(tmp_path / "r.csv", since, until, calls, stations, unknown)
    mine.write_csv(tmp_path / "m.csv")
    assert (tmp_path / "m.csv").read_bytes() == (tmp_path / "r.csv").read_bytes()
    usage_report.write_html(tmp_path / "r.html", since, until, calls, stations, unknown)
    mine.write_html(tmp_path / "m.html")
    assert STAMP.sub("", (tmp_path / "m.html").read_text(encoding="utf-8")) == STAMP.sub("", (tmp_path / "r.html").read_text(encoding="utf-8"))
