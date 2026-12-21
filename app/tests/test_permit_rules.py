"""core.ui.watch_logic's permit-rule functions (C) against app/usage_monitor.py (Python)."""
import random
from types import SimpleNamespace

import pytest

from app import usage_monitor as um
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.permit_available(), reason="protocol_core has no permit-rule functions")

CHANNELS = ["3R CH15", "3r15", "CH 07", "ch7", "7", "351.29375", "351.29375MHz", "351.3", " 3R 15 ", "15", "CH015", "R15",
            "指令 CH3", "3T（予備）CH71", "3T(予備)71", "CH", "abc", "", "  ", "0", "007", "1.5e2", "x.y", "2R2", "1R-2", "CH 3 4"]
SEPARATORS = [",", " , ", "/", "、", "，", " ", ""]
CSMS = ["A1", "B2", " C3 ", "", "  ", "日本局", "D 4"]
UCS = ["", "98", "98,137", "98 137", "512", "0", "511", "abc", "1,2,,3", "*", "-", "任意", "12/13", "5、6", "007"]
KEYS = ["", "12345", "10-12345", "0", "32768", "16-1", "1-0", "abc", "5,10-7", "7 7"]
SECRETS = ["", "ON", "off", "1", "0", "秘話", "平文", "*", "-", "任意", "maybe", " on "]
NOTES = ["", "x", " メモ ", "a,b", 'q"q']
DATES = ["", "2026-12-05", " 2026-01-01 ", "2026-1-1", "20261205", "abcd-ef-gh"]


def channel_text(rng):
    return rng.choice(SEPARATORS).join(rng.choice(CHANNELS) for _ in range(rng.randrange(0, 4)))


def arguments(rng):
    return (rng.choice(CSMS), rng.choice(UCS), rng.choice(KEYS), channel_text(rng), rng.choice(SECRETS), rng.choice(NOTES),
            rng.choice(DATES))


def python_parse(*args):
    try:
        return um.reference.parse.__func__(um.PermitRule, *args)
    except ValueError as error:
        return str(error)


def native_parse(*args):
    try:
        return native.parse_rule(*args)
    except ValueError as error:
        return str(error)


def test_channel_key_matches():
    rng = random.Random(31)
    for text in CHANNELS + [channel_text(rng) for _ in range(500)]:
        assert native.channel_key(text) == um.reference.channel_key(text), repr(text)


def test_parse_and_cells_match():
    rng = random.Random(33)
    for _ in range(6000):
        args = arguments(rng)
        expected, got = python_parse(*args), native_parse(*args)
        assert got == expected, args
        if not isinstance(expected, str):
            assert got.registered == expected.registered
            assert native.rule_cells(expected) == um.reference.cells(expected), args


def random_call(rng):
    ended = rng.random() < .5
    return SimpleNamespace(csm=rng.choice((None, "A1", "B2", "C3")), ended=ended, data=rng.random() < .2,
                           user_code=rng.choice((None, 98, 137, 5, 600)), encrypted=rng.choice((None, True, False)),
                           key=rng.choice((None, 12345, 10 * 32768 + 7, 0)), key_estimated=rng.random() < .4)


def test_evaluate_matches():
    rng = random.Random(35)
    for _ in range(4000):
        rules = []
        for _ in range(rng.randrange(0, 4)):
            rule = python_parse("A1", rng.choice(UCS[:6]), rng.choice(KEYS[:5]), channel_text(rng), rng.choice(SECRETS[:6]),
                                rng.choice(NOTES))
            if not isinstance(rule, str):
                rules.append(rule)
        call = random_call(rng)
        keys = frozenset(rng.sample(["3R15", "7", "3", 351293750, 351300000], rng.randrange(0, 4)))
        table = {call.csm: rules} if call.csm and rng.random() < .85 else {}
        assert native.evaluate_call(call, table, keys) == um.reference.evaluate(call, table, keys), (call, rules, keys)


def test_load_and_save_match(tmp_path):
    rng = random.Random(37)
    for trial in range(30):
        rules = []
        for _ in range(rng.randrange(0, 12)):
            rule = python_parse(*arguments(rng))
            if not isinstance(rule, str):
                rules.append(rule)
        reference, mine = tmp_path / f"ref{trial}.csv", tmp_path / f"mine{trial}.csv"
        um.reference.save_rules(reference, rules)
        native.save_permit_rules(mine, rules)
        assert mine.read_bytes() == reference.read_bytes()
        assert native.load_permit_rules(reference) == um.reference.load_rules(reference)
    # hand-written files: comments, blank lines, a short row, a bad row, extra columns, quotes, CRLF/LF, no registered column
    text = ("﻿# comment\n\ncsm,uc,key,ch,secret,note\n"
            'A1,98,,3R15,ON,"a, b"\r\nB2,999,,,,\r\n   # indented comment\r\nC3\n,5,,,,\nD4,1,,,,n,2026-01-01,extra\n')
    path = tmp_path / "hand.csv"
    path.write_bytes(text.encode("utf-8"))
    assert native.load_permit_rules(path) == um.reference.load_rules(path)
    assert native.load_permit_rules(tmp_path / "missing.csv") == um.reference.load_rules(tmp_path / "missing.csv")
