"""core.ui.watch_logic.NativeQualityLog (C) against app/station_quality.QualityLog + usage_views.quality_view (Python)."""
import csv
import glob
import random
import time
from pathlib import Path

import pytest

from app import station_quality, usage_monitor as um, usage_views
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.quality_available(), reason="protocol_core has no quality-view functions")

LABELS = ["3R CH15", "CH 07", "3T CH71", "指令 CH3", "R15"]
CSMS = [None, "", "A1", "B2", "C3", "日本局", "AB12"]


def write_logs(folder, rng, now, days=4):
    folder.mkdir(parents=True, exist_ok=True)
    for back in range(days):
        moment = now - back * 86400
        path = folder / f"usage_{time.strftime('%Y-%m-%d', time.localtime(moment))}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(um.LOG_HEADER)
            for _ in range(rng.randrange(20, 120)):
                voice = rng.randrange(0, 600)
                received = rng.randrange(1, 300)
                reception = dict(received=received, lost=rng.randrange(0, 30), loss_unknown=rng.choice((0, 0, 0, 1)),
                                 voice=voice, fec_bad=rng.randrange(0, voice + 1), unknown=rng.randrange(0, 5),
                                 fec_unknown=rng.choice((0, 0, 0, 2)), max_gap_ms=rng.choice((0, 80, 480)))
                call = um.CallRecord(1, rng.choice(LABELS), 351.2e6, moment - rng.randrange(0, 80000), 0.0, rng.choice(CSMS),
                                     rng.choice((None, 5, 98)), rng.choice((None, True, False)), None,
                                     data=rng.random() < .1)
                call.last_open = call.started + rng.choice((1.0, 20.5))
                if rng.random() < .8:
                    call.add_quality(rng.choice((None, 8.0, 12.34, 20.0, 31.7)), rng.choice((None, 100.0, 87.5, 0.0)))
                if rng.random() < .75 and not call.data:
                    call.reception = reception
                row = list(um.reference.call_log_row(call, call.started, {}))
                if not CSMS and False:
                    pass
                writer.writerow(row)


def python_view(folder, aliases, now, **view):
    log = station_quality.QualityLog(lambda: folder)
    by_channel = view["by_channel"]
    stations = (log.channels if by_channel else log.stations)(now - view["days"] * 86400, now)
    return usage_views.quality_view(stations, aliases, now=now, **view)


def normal(result):
    chart = dict(result["chart"])
    chart["points"] = sorted(chart["points"], key=lambda point: tuple(-1 if v is None else v for v in point))
    return dict(result, chart=chart)


def same(got, want):
    got, want = normal(got), normal(want)
    assert got["total"] == want["total"] and got["selected"] == want["selected"]
    assert got["rows"] == want["rows"]
    assert got["chart"] == want["chart"]


def test_random_logs_match(tmp_path):
    rng = random.Random(51)
    now = time.time()
    write_logs(tmp_path / "monitor", rng, now)
    folder = tmp_path / "monitor"
    aliases = {"A1": "受付", "B2": "倉庫 前", "日本局": "本社"}
    mine = native.NativeQualityLog()
    for trial in range(120):
        view = dict(days=rng.choice((1, 2, 7, 30)), by_channel=rng.random() < .4,
                    metric=rng.choice(("loss", "fec", "valid", "crc")),
                    terms=rng.choice(([], ["a1"], ["ch15"], ["受付", "b2"], ["zz"], ["ch", "3t"], ["本社"])),
                    min_calls=rng.choice((0, 1, 5, 20)), measured_only=rng.random() < .4, shared_axis=rng.random() < .5,
                    shared_level=rng.random() < .5,
                    selected=rng.choice((None, "A1", "B2", "3R CH15", "nobody", "日本局")))
        want = python_view(folder, aliases, now, **view)
        got = mine.view(folder, aliases, now=now, **view)
        same(got, want)


def test_log_grows_between_views(tmp_path):
    rng = random.Random(53)
    now = time.time()
    folder = tmp_path / "monitor"
    write_logs(folder, rng, now, days=2)
    mine = native.NativeQualityLog()
    view = dict(days=7, by_channel=False, metric="loss", terms=[], min_calls=0, measured_only=False, shared_axis=False,
                shared_level=False, selected=None)
    first = mine.view(folder, {}, now=now, **view)
    same(first, python_view(folder, {}, now, **view))
    today = folder / f"usage_{time.strftime('%Y-%m-%d', time.localtime(now))}.csv"
    call = um.CallRecord(1, "CH 07", 351.2e6, now - 5, now - 1, "NEWCSM", 5, True, None)
    call.add_quality(15.0, 99.0)
    with today.open("a", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerow(um.reference.call_log_row(call, call.started, {}))
    same(mine.view(folder, {}, now=now, **view), python_view(folder, {}, now, **view))


@pytest.mark.skipif(not glob.glob(r"D:\ai\DCR_Receiver\data\monitor\usage_*.csv"), reason="no real logs here")
def test_real_logs_match(tmp_path):
    import shutil
    folder = tmp_path / "monitor"   # a snapshot: the receiver may be appending to today's log while this runs
    folder.mkdir()
    for name in glob.glob(r"D:\ai\DCR_Receiver\data\monitor\usage_*.csv"):
        shutil.copyfile(name, folder / Path(name).name)
    newest = max(glob.glob(str(folder / "usage_*.csv")))
    now = time.mktime(time.strptime(Path(newest).stem[6:], "%Y-%m-%d")) + 86399
    mine = native.NativeQualityLog()
    for by_channel in (False, True):
        for metric in ("loss", "valid", "crc"):
            view = dict(days=30, by_channel=by_channel, metric=metric, terms=[], min_calls=1, measured_only=True,
                        shared_axis=True, shared_level=True, selected=None)
            same(mine.view(folder, {"A1": "x"}, now=now, **view), python_view(folder, {"A1": "x"}, now, **view))
