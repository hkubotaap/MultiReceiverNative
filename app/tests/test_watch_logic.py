"""core.ui.watch_logic (C) against app/iq_trigger, band_patrol, call_notifier and health_watch (Python)."""
import random
from types import SimpleNamespace

import pytest

from app import band_patrol, call_notifier, health_watch, iq_trigger
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.available(), reason="protocol_core has no watch-logic functions")


def random_list(rng):
    pieces = ["CH3", "ch 03", "Ch.07", "ch0", "CH 12", "351.2125", "351212500", "351.2625,", "、", "，", " ", ",", "  ",
              "142.934375", "1e6", ".5", "0", "-5", "abc", "ch", "chx", "CH0030", "146.98", "351.2625MHz", "\t", "12.", "+7"]
    # a channel number is a handful of digits in any real list: no digits glued to it (CH 12351212500 is a channel
    # number beyond int range, which the C code caps)
    return "".join(rng.choice(pieces) + rng.choice((" ", ",", ", ")) for _ in range(rng.randrange(0, 9)))


def test_target_lists_match():
    rng = random.Random(3)
    for _ in range(4000):
        text = random_list(rng)
        assert native.parse_targets(text) == iq_trigger.parse_targets(text), repr(text)
        assert native.format_targets(text) == iq_trigger.format_targets(text), repr(text)
        assert native.parse_user_codes(text) == call_notifier.parse_user_codes(text), repr(text)
    assert native.parse_targets("CH3, 351.2125 142,934375") == iq_trigger.parse_targets("CH3, 351.2125 142,934375")


def test_summary_warning_and_file_tag_match():
    rng = random.Random(5)
    for _ in range(3000):
        codes = sorted(rng.sample(range(0, 300), rng.randrange(0, 4)))
        slots = sorted(rng.sample(range(1, 40), rng.randrange(0, 4)))
        hz = sorted(rng.choice((351212500, 351262500, 142934375, 351000000, 100000000)) + rng.randrange(0, 3) * 6250
                    for _ in range(rng.randrange(0, 4)))
        labels = {slot: rng.choice(("", "3T CH71", "指令 CH%d" % slot)) for slot in slots if rng.random() < .5}
        assert native.summary_text(codes, slots, hz, labels) == iq_trigger.summary_text(codes, slots, hz, labels)
        assert native.summary_text(codes, slots, hz) == iq_trigger.summary_text(codes, slots, hz)
        on = rng.random() < .5
        assert native.warning_text(on, codes, slots, hz) == iq_trigger.warning_text(on, codes, slots, hz)
        notice = SimpleNamespace(user_code=rng.choice((None, 0, 98, 137)))
        frequency = rng.choice((None, 0, 351212500, 142934375))
        assert native.file_tag(notice, frequency) == iq_trigger.file_tag(notice, frequency)


def test_patrol_due_matches():
    rng = random.Random(9)
    for _ in range(300):
        settings = band_patrol.PatrolSettings(bands=("a", "b"), dwell_sec=rng.choice((10, 30, 60)), hold=rng.random() < .7,
                                              hang_sec=rng.choice((1, 5, 20)), max_stay_sec=rng.choice((0, 20, 300)))
        reference, c = band_patrol.BandPatrol(), native.NativeBandPatrol()
        now = rng.random() * 1000
        reference.reset(now)
        c.reset(now)
        for _ in range(200):
            now += rng.choice((.5, 1, 3, 8, 40))
            active = rng.random() < .3
            assert c.due(now, settings, active) == reference.due(now, settings, active)
            assert c.last_active == reference.last_active
            if rng.random() < .05:
                reference.arrive(now)
                c.arrive(now)


def view(rng):
    sacch = rng.choice((None, {}, {"UserCode": rng.choice((98, 137, 5))}, {"CallStat": 1}, {"UserCode": 98, "CallStat": 1}))
    return SimpleNamespace(rx_status=rng.choice(("OPEN", "OPEN", "CLOSED")), csm=rng.choice((None, "", "A1", "B2")),
                           sacch=sacch, audio_status=rng.choice(("Playing", "Key required", "Replaying from start", "")))


def test_call_notifier_and_trigger_match():
    rng = random.Random(13)
    freqs = {1: 351212500, 2: 351262500, 3: 351300000, 4: 142934375}
    for trial in range(60):
        rules = call_notifier.NotifyRules(
            frequencies=frozenset(rng.sample(sorted(freqs.values()), rng.randrange(0, 3))),
            csms=frozenset(rng.sample(["A1", "B2", "C3"], rng.randrange(0, 3))),
            user_codes=frozenset(rng.sample([98, 137, 5], rng.randrange(0, 3))))
        cooldown = rng.choice((0, 10, 60))
        reference, c = call_notifier.CallNotifier(), native.NativeCallNotifier()
        trigger_ref, trigger_c = iq_trigger.IqTrigger(), native.NativeIqTrigger()
        now, channels = 100.0, {}
        for _ in range(300):
            now += rng.choice((.2, .5, 1, 2.5, 5))
            for slot in rng.sample(sorted(freqs), rng.randrange(0, 5)):
                channels[slot] = view(rng)
            for slot in rng.sample(sorted(channels), len(channels) // 2):
                channels[slot] = view(rng)
            if rng.random() < .1:
                channels.pop(rng.choice(sorted(channels)), None) if channels else None
            ordered = dict(channels)
            lookup = lambda slot: freqs.get(slot)
            expected = reference.update(ordered, rules, lookup, now, cooldown)
            assert c.update(ordered, rules, lookup, now, cooldown) == expected
            codes, hz = sorted(rules.user_codes), sorted(rules.frequencies)
            got = trigger_c.update(ordered, codes, hz, lookup, now, cooldown or 60)
            want = trigger_ref.update(ordered, codes, hz, lookup, now, cooldown or 60)
            assert got == want


def test_health_watcher_matches():
    rng = random.Random(17)
    for _ in range(200):
        settings = health_watch.HealthSettings(stall=rng.random() < .8, freq_hz=rng.choice((0, 200, 300)),
                                               quiet_minutes=rng.choice((0, 1, 5)))
        reference, c = health_watch.HealthWatcher(), native.NativeHealthWatcher()
        now = rng.random() * 100
        reference.reset(now)
        c.reset(now)
        for _ in range(400):
            now += rng.choice((1, 10, 30, 70))
            state = rng.choice((None, "STALLED", "RUNNING"))
            freq = rng.choice((None, {}, {"channels": 1, "estimate_hz": 500.0}, {"channels": 5, "estimate_hz": 450.5},
                               {"channels": 3, "estimate_hz": -320.2}, {"channels": 4, "estimate_hz": 40.0},
                               {"channels": "x"}, "bad"))
            active = rng.random() < .1
            expected = reference.update(now, settings, backend_state=state, freq_error=freq, active=active)
            assert c.update(now, settings, backend_state=state, freq_error=freq, active=active) == expected
            if rng.random() < .02:
                reference.reset(now)
                c.reset(now)
