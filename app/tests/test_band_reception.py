# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Per-band switches in the profile's [reception]: 4値FSK, π/4 DQPSK (all channels), the IQ methods."""
import json

import pytest

from core.rf import reception_plan
from core.rf.backend_config import load_config_file
from core.rf.channel_plan import BANDS_BY_KEY
from tests.test_native_controller import TunerSupervisor, make_controller


def test_switches_resolve_per_band_then_default_then_builtin():
    plan = reception_plan.parse({"dqpsk": True, "iq_trigger": False,
                                 "t99_142": {"fsk": False, "dqpsk": False, "iq_manual": False}})
    band = reception_plan.resolve(plan, BANDS_BY_KEY["t99_142"])
    assert (band.fsk, band.dqpsk, band.iq_channel, band.iq_manual, band.iq_trigger) == (False, False, True, False, False)
    other = reception_plan.resolve(plan, BANDS_BY_KEY["351"])
    assert (other.fsk, other.dqpsk, other.iq_channel, other.iq_manual, other.iq_trigger) == (True, True, True, True, False)
    nothing = reception_plan.resolve(reception_plan.parse(None), None)
    assert (nothing.fsk, nothing.dqpsk, nothing.iq_channel, nothing.iq_manual, nothing.iq_trigger) == (True, False, True, True, True)
    with pytest.raises(ValueError):
        reception_plan.parse({"fsk": "yes"})


def test_switches_are_written_as_toml_booleans(tmp_path):
    profile = tmp_path / "p.toml"
    profile.write_text("[sdr]\ndriver = 'rtlsdr'\n", encoding="utf-8")
    reception_plan.write(profile, "351", "dqpsk", "on")
    reception_plan.write(profile, "351", "fsk", "off")
    reception_plan.write(profile, "", "iq_trigger", "off")
    text = profile.read_text(encoding="utf-8")
    assert "dqpsk = true" in text and "fsk = false" in text and "iq_trigger = false" in text
    load_config_file(profile)
    assert reception_plan.resolve(reception_plan.load(profile), BANDS_BY_KEY["351"]).dqpsk is True
    reception_plan.write(profile, "351", "fsk", "auto")                       # auto removes the entry
    assert "fsk" not in text.replace("fsk = false", "") or reception_plan.load(profile).band_choice("351").fsk is None
    overview = reception_plan.overview(str(profile), "351")
    row = next(row for row in overview["bands"] if row["key"] == "351")
    assert row["dqpsk"] is True and row["fsk"] is True and row["iq_trigger"] is False and row["own_switches"]["dqpsk"] is True
    with pytest.raises(ValueError):
        reception_plan.write(profile, "351", "dqpsk", "maybe")


def _controller(tmp_path, monkeypatch, toml):
    own = TunerSupervisor()
    monkeypatch.setattr("core.ui.controller.frame_from_aggregator", lambda *a, **kw: None)
    c = make_controller(tmp_path, factory=lambda *a, **kw: setattr(own, "options", kw) or own, holder_check=lambda: [])
    profile = tmp_path / "p.toml"
    profile.write_text("[sdr]\ndriver = 'rtlsdr'\n" + toml, encoding="utf-8")
    c._apply(dict(action="profile_open", path=str(profile)))
    return c, own, profile


def test_dqpsk_on_for_the_band_starts_the_all_channel_scan(tmp_path, monkeypatch):
    c, own, profile = _controller(tmp_path, monkeypatch, "")
    c._apply(dict(action="band", value="351"))
    c._apply(dict(action="reception_plan", band="351", field="dqpsk", value="on"))
    c._apply(dict(action="start"))
    args = own.options["backend_args"]
    assert "--dqpsk-rtcm" in args and "--dqpsk-scan" in args and "--dqpsk-no-iq" not in args and "--no-fsk" not in args
    c._stop()
    c._apply(dict(action="reception_plan", band="351", field="iq_channel", value="off"))
    c._apply(dict(action="reception_plan", band="351", field="fsk", value="off"))
    c._apply(dict(action="start"))
    args = own.options["backend_args"]
    assert "--dqpsk-scan" in args and "--dqpsk-no-iq" in args and "--no-fsk" in args
    c._stop()
    c._apply(dict(action="reception_plan", band="351", field="dqpsk", value="off"))
    c._apply(dict(action="start"))
    assert "--dqpsk-rtcm" not in own.options["backend_args"]            # the band's switch is off, the data tab is off
    c._stop()


def test_a_band_with_other_switches_needs_a_restart_and_the_capture_gates_follow(tmp_path, monkeypatch):
    c, own, profile = _controller(tmp_path, monkeypatch,
                                  "\n[reception.467]\nfsk = false\niq_manual = false\niq_trigger = false\n")
    c._apply(dict(action="band", value="351"))
    c._apply(dict(action="start"))
    assert c._session_signature == (True, False, True)
    c.band = "467"
    assert c._reception_signature() == (False, False, True)
    assert c._switch_band_live() is False                                    # another 4値FSK setting: not a live retune
    assert c._band_reception().iq_manual is False and c._band_reception().iq_trigger is False
    c._stop()
