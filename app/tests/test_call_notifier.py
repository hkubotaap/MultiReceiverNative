# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from app.call_notifier import CallNotifier, NotifyRules, parse_csm_list, parse_user_codes
from core.pipeline.multi_stack_dashboard import ChannelView

FREQS = {3: 351_212_500, 4: 351_218_750}


def view(channel, csm=None, uc=None, open_=True, call_stat=0):
    sacch = {"UserCode": uc, "CallStat": call_stat} if uc is not None else None
    return ChannelView(channel, rx_status="OPEN" if open_ else "CLOSE", csm=csm, sacch=sacch)


def run(notifier, rules, now, *views, cooldown=60):
    return notifier.update({v.channel_id: v for v in views}, rules, FREQS.get, now, cooldown)


def test_frequency_rule_waits_briefly_for_caller_identity():
    notifier, rules = CallNotifier(), NotifyRules(frequencies=frozenset({351_212_500}))
    assert run(notifier, rules, 10.0, view(3)) == []
    notices = run(notifier, rules, 10.4, view(3, csm="200100002"))
    assert [(n.channel_id, n.reasons, n.csm) for n in notices] == [(3, ("周波数",), "200100002")]
    assert run(notifier, rules, 10.6, view(3, csm="200100002")) == []  # once per call


def test_frequency_rule_fires_without_identity_after_wait():
    notifier, rules = CallNotifier(), NotifyRules(frequencies=frozenset({351_212_500}))
    assert run(notifier, rules, 10.0, view(3)) == []
    assert [n.csm for n in run(notifier, rules, 11.1, view(3))] == [None]


def test_csm_and_user_code_rules_match_on_any_channel():
    notifier = CallNotifier()
    rules = NotifyRules(csms=frozenset({"200100002"}), user_codes=frozenset({12}))
    assert run(notifier, rules, 1.0, view(4)) == []
    notices = run(notifier, rules, 1.2, view(4, csm="200100002", uc=12, call_stat=1))
    assert notices[0].reasons == ("CSM", "ユーザーコード") and notices[0].encrypted
    assert run(notifier, rules, 1.3, view(3, uc=99)) == []


def test_cooldown_suppresses_same_caller_but_not_new_callers():
    notifier, rules = CallNotifier(), NotifyRules(csms=frozenset({"A", "B"}))
    assert len(run(notifier, rules, 0.0, view(3, csm="A"))) == 1
    # Call ends (gap > 2 s) and the same station calls again within the cooldown.
    assert run(notifier, rules, 5.0, view(3, csm="A")) == []
    assert len(run(notifier, rules, 9.0, view(3, csm="B"))) == 1
    assert len(run(notifier, rules, 70.0, view(3, csm="A"))) == 1


def test_zero_cooldown_notifies_every_call_and_closed_channels_are_ignored():
    notifier, rules = CallNotifier(), NotifyRules(csms=frozenset({"A"}))
    assert len(run(notifier, rules, 0.0, view(3, csm="A"), cooldown=0)) == 1
    assert run(notifier, rules, 1.0, view(3, csm="A", open_=False), cooldown=0) == []
    assert len(run(notifier, rules, 4.0, view(3, csm="A"), cooldown=0)) == 1


def test_empty_rules_and_list_parsing():
    assert not NotifyRules()
    assert run(CallNotifier(), NotifyRules(), 0.0, view(3, csm="A")) == []
    assert parse_csm_list("200100002, 200512345 200100002、x") == ["200100002", "200512345", "x"]
    assert parse_user_codes("12, 3a, 34 12、56") == [12, 34, 56]
