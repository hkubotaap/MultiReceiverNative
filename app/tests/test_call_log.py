"""core.ui.watch_logic's call-log functions (C) against app/usage_monitor.py (Python)."""
import csv
import random
import time

import pytest

from app import usage_monitor as um
from core.audio.reception_quality import COUNT_FIELDS
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.log_available(), reason="protocol_core has no call-log functions")

LABELS = ["3R CH15", "CH 07", "7", "351.29375", "指令 CH3", "3T CH71", "R15", "CH1", ""]
CSMS = [None, "", "A1", "B2", "日本局"]
REASONS = [(), ("UC不一致",), ("chは範囲外", "秘話ON/OFF未確定"), ("許可リストにないCSM",)]
STAMPS = ["2026-12-05 11:22:33", "2026-02-29 00:00:00", "2024-02-29 23:59:59", "2026-13-01 00:00:00", "2026-12-32 00:00:00",
          "2026-12-05 24:00:00", "2026-12-05 11:60:00", "2026-12-05 11:22:60", "2026-12-05 11:22:61", "2026-12-05 11:22:62",
          "2026-12-05T11:22:33", "2026-12-05 11:22:3", "", "abcd-ef-gh ij:kl:mn", "1999-12-31 23:59:59", "2038-01-19 03:14:08"]


def python_stamp(text):
    try:
        return um.reference.parse_log_stamp(text)
    except (ValueError, OverflowError) as error:
        return type(error).__name__


def native_stamp(text):
    try:
        return native.parse_log_stamp(text)
    except ValueError:
        return "ValueError"


def test_stamps_match():
    for text in STAMPS:
        want, got = python_stamp(text), native_stamp(text)
        assert got == want or (want == "OverflowError" and got == "ValueError"), (text, want, got)
    rng = random.Random(41)
    for _ in range(3000):
        text = "%04d-%02d-%02d %02d:%02d:%02d" % (rng.randrange(1971, 2037), rng.randrange(0, 14), rng.randrange(0, 33),
                                                 rng.randrange(0, 26), rng.randrange(0, 62), rng.randrange(0, 63))
        want, got = python_stamp(text), native_stamp(text)
        assert got == want or (want == "OverflowError" and got == "ValueError"), (text, want, got)


def test_unpadded_stamps_match():
    rng = random.Random(42)
    for _ in range(4000):
        text = "%d-%d-%s%d%s%d:%d:%d" % (rng.randrange(1971, 2037), rng.randrange(0, 14), rng.choice(("", "0", " ")),
                                           rng.randrange(0, 33), rng.choice((" ", "  ", "	")), rng.randrange(0, 26),
                                           rng.randrange(0, 62), rng.randrange(0, 63))
        want, got = python_stamp(text), native_stamp(text)
        assert got == want or (want == "OverflowError" and got == "ValueError"), (text, want, got)


def random_call(rng):
    data = rng.random() < .2
    key = rng.choice((None, 5, 12345, 10 * 32768 + 7, 32767))
    call = um.CallRecord(
        rng.randrange(0, 30), rng.choice(LABELS), rng.choice((None, 351293750.0, 142934375.0, 0.0, 351212500.5)),
        1.7e9 + rng.random() * 1e6, 0.0, rng.choice(CSMS), rng.choice((None, 0, 98, 511)), rng.choice((None, True, False)),
        key, verdict=rng.choice((um.OK, um.VIOLATION, um.UNREGISTERED, um.UNVERIFIED, um.PENDING, um.NO_CSM)),
        reasons=rng.choice(REASONS), key_estimated=key is not None and rng.random() < .4, data=data)
    call.last_open = call.started + rng.choice((0, .04, 1.25, 60.55, -3))
    for _ in range(rng.randrange(0, 3)):
        call.add_quality(rng.choice((None, 12.34, 0.05, -3.0)), rng.choice((None, 100.0, 99.5, 0.5)))
    if rng.random() < .7:
        received = rng.randrange(1, 500)
        voice = rng.randrange(0, 900)
        call.reception = dict(received=received, lost=rng.randrange(0, 50), loss_unknown=rng.randrange(0, received + 1),
                              voice=voice, fec_bad=rng.randrange(0, voice + 1), unknown=rng.randrange(0, 9),
                              fec_unknown=rng.randrange(0, 9), max_gap_ms=rng.choice((0, 80, 640)))
    return call


def test_rows_match():
    rng = random.Random(43)
    aliases = {"A1": "受付", "B2": "a,b", "日本局": "局 \"x\""}
    for _ in range(3000):
        call = random_call(rng)
        wall = 1.7e9 + rng.random() * 1e7
        want = tuple(str(value) for value in um.reference.call_log_row(call, wall, aliases))
        assert native.log_row(call, wall, aliases) == want, call
        assert native.log_row(call, wall) == tuple(str(value) for value in um.reference.call_log_row(call, wall))


def test_read_log_matches(tmp_path):
    rng = random.Random(47)
    for trial in range(20):
        path = tmp_path / f"usage_{trial}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(um.LOG_HEADER)
            for _ in range(rng.randrange(0, 40)):
                row = list(um.reference.call_log_row(random_call(rng), 1.7e9 + rng.random() * 1e7, {"A1": "受付"}))
                if rng.random() < .15:
                    row = row[:rng.choice((10, 11, 12, 14, 18))]   # an older log: fewer columns
                if rng.random() < .1:
                    row[rng.randrange(0, len(row))] = rng.choice(("", "x", "9", "  7 ", "1_0", "-"))
                writer.writerow(row)
            if rng.random() < .3:
                handle.write("\n\nbroken,row\n")
        assert native.read_log(path) == um.reference.read_call_log(path), path
    assert native.read_log(tmp_path / "missing.csv") == um.reference.read_call_log(tmp_path / "missing.csv") == []
