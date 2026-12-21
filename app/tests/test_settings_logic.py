"""core.ui.watch_logic's settings functions (C) against app/rf_settings, dqpsk_settings and dqpsk_overlay (Python)."""
import random

import pytest

from app import dqpsk_overlay, dqpsk_settings, rf_settings
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.settings_available(), reason="protocol_core has no settings-logic functions")

TEXTS = ["", "local", "client", "server", "bogus", "127.0.0.1", "0.0.0.0", " 192.168.0.5 ", "host name", "ホスト　名", "ホスト",
         "1234567890123456", "short", "x" * 40, "cs16", "cs8", "cf32", "frames", "weird", "9850", "5", " 7 ", "+3", "1_0", "5.0",
         "-4", "True", "true", "TRUE", "1", "0", "false", "no", "351.200", "351.2, 351.3", "data/dqpsk", "D:\\data\\x"]
VALUES = [None, True, False, 0, 1, 12, 5.0] + TEXTS


def getter(rng, defaults, prefix=""):
    table = {key: rng.choice(VALUES) if rng.random() < .8 else "<default>" for key in defaults}

    def get(name, default):
        key = name[len(prefix):] if prefix else next(k for k, v in rf_settings.KEYS.items() if v == name)
        return default if table[key] == "<default>" else table[key]
    return get


def test_rf_read_validate_hint_and_arguments_match():
    rng = random.Random(21)
    for _ in range(3000):
        get = getter(rng, rf_settings.DEFAULTS)
        expected = rf_settings.read(get)
        assert native.rf_read(get) == expected
        try:
            rf_settings.validate(expected)
            wanted = None
        except ValueError as error:
            wanted = str(error)
        try:
            native.rf_validate(expected)
            got = None
        except ValueError as error:
            got = str(error)
        assert got == wanted, expected
        assert native.rf_hint(expected["mode"], expected["iq_format"]) == rf_settings.hint(expected["mode"], expected["iq_format"])
        assert native.rf_host_tip(expected["mode"]) == rf_settings.host_tip(expected["mode"])
        assert native.rf_start_arguments(expected, "p/rem.toml", -42.5) == rf_settings.start_arguments(expected, "p/rem.toml", -42.5)


def test_dqpsk_read_and_arguments_match():
    rng = random.Random(23)
    for _ in range(3000):
        get = getter(rng, dqpsk_settings.DEFAULTS, "dqpsk/")
        expected = dqpsk_settings.read(get)
        assert native.dqpsk_read(get) == expected
        try:
            wanted = dqpsk_settings.backend_args(expected)
        except ValueError:
            wanted = ValueError
        try:
            got = native.dqpsk_backend_args(expected)
        except ValueError:
            got = ValueError
        assert got == wanted, expected


def test_dqpsk_frequency_lists():
    base = dict(enabled=True, scan=False, save_data=True, save_iq=True, directory="d")
    for text in ("351.2", "351.2,351.3", "351.2, 351.2", "", " ", "0", "-5", "x", "1,2,3,4,5,6,7,8", "1,2,3,4,5,6,7,8,9",
                 "351.2,", ",351.2", "1e2", "inf", "nan", "351.2 351.3"):
        for scan in (False, True):
            values = dict(base, frequencies=text, scan=scan)
            try:
                wanted = dqpsk_settings.backend_args(values)
            except ValueError:
                wanted = ValueError
            try:
                got = native.dqpsk_backend_args(values)
            except ValueError:
                got = ValueError
            assert got == wanted, (text, scan)


def test_dqpsk_activity_matches():
    rng = random.Random(25)
    for _ in range(100):
        reference, c = dqpsk_overlay.DqpskActivity(), native.NativeDqpskActivity()
        now, counts = 100.0, {}
        for _ in range(300):
            now += rng.choice((.1, .3, .6, 2, 5))
            states = {}
            for frequency in rng.sample((351212500, 351262500, 351300000), rng.randrange(0, 4)):
                counts[frequency] = counts.get(frequency, 0) + rng.choice((0, 0, 1, 2))
                if rng.random() < .05:
                    counts[frequency] = 0
                states[frequency] = dict(confirmed_bursts=counts[frequency],
                                         burst_seconds=rng.choice((None, 0, .2, 1.5, 9)))
            assert c.update(states, now) == reference.update(states, now)
            if rng.random() < .02:
                reference.clear()
                c.clear()
