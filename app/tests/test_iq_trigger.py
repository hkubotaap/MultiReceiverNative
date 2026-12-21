# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from app.iq_trigger import IqTrigger, file_tag, format_targets, parse_frequencies, parse_targets, prune
from core.pipeline.multi_stack_dashboard import ChannelView

FREQS = {3: 351_212_500, 11: 351_262_500}


def view(channel, uc=None, open_=True):
    sacch = {"UserCode": uc, "CallStat": 0} if uc is not None else None
    return ChannelView(channel, rx_status="OPEN" if open_ else "CLOSE", sacch=sacch)


def run(trigger, now, *views, codes=(98,), freqs=()):
    return trigger.update({v.channel_id: v for v in views}, codes, freqs, FREQS.get, now)


def test_parse_frequencies_accepts_mhz_and_hz():
    assert parse_frequencies("351.2125, 351262500、abc 0") == [351_212_500, 351_262_500]


def test_channels_resolve_to_frequencies_and_are_normalised():
    assert parse_frequencies("CH3, ch 11 CH99 351.2125", FREQS) == [351_212_500, 351_262_500]
    assert parse_frequencies("CH3") == []                       # no band known: nothing to match
    assert parse_frequencies("3", FREQS) == [3_000_000]         # a bare number is a frequency (3 MHz), not a channel
    assert parse_targets("ch03、351.2625 CH3") == ([3], [351_262_500])
    assert format_targets("351.2625 ch3, CH11") == "CH03, CH11, 351.2625"


def test_matching_user_code_triggers_once_per_call():
    trigger = IqTrigger()
    assert run(trigger, 1.0, view(3)) is None
    notice = run(trigger, 1.2, view(3, uc=98))
    assert (notice.channel_id, notice.user_code) == (3, 98)
    assert file_tag(notice, FREQS[3]) == "trig_uc98_351.2125MHz"
    assert run(trigger, 1.4, view(3, uc=98)) is None
    assert run(trigger, 1.6, view(11, uc=79)) is None      # another user code is ignored


def test_frequency_rule_and_no_rules():
    trigger = IqTrigger()
    notice = run(trigger, 5.0, view(11), codes=(), freqs=(351_262_500,))
    assert notice is None                                    # waits briefly for the caller's identity
    assert run(trigger, 6.1, view(11), codes=(), freqs=(351_262_500,)).channel_id == 11
    assert run(IqTrigger(), 1.0, view(3, uc=98), codes=(), freqs=()) is None


def test_prune_removes_oldest_triggered_captures_only(tmp_path):
    names = [f"20261117_10000{i}_trig_uc98_351.2125MHz.cf32" for i in range(5)]
    for name in names + ["20261117_090000.cf32"]:
        (tmp_path / name).write_bytes(b"x")
        (tmp_path / (name + ".json")).write_text("{}")
    assert prune(tmp_path, 2) == 3
    left = sorted(p.name for p in tmp_path.glob("*.cf32"))
    assert left == ["20261117_090000.cf32"] + names[3:]
    assert not (tmp_path / (names[0] + ".json")).exists()
