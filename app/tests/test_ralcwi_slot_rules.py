# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""実機スロット規則: the DJ-DP10's per-slot bit masks, undone before the code table's synthesis. Synthetic payloads only."""
import numpy as np
import pytest

from core.audio import independent_ralcwi as native
from core.audio import ralcwi_codec
from core.audio.ralcwi_slot_rules import SlotRules

# The DJ-DP10's repeated idle packet captured on CH16 (DCR-PTT live_voice.RALCWI_WIRE_SILENCE).
RADIO_IDLE = bytes.fromhex("92f2d3173e3a09d728140f12ecdbd65d4fb3850a2b339812b0d2654a66b30769f0607aa8")


@pytest.fixture(scope="module")
def model():
    return ralcwi_codec.require().load_model()


def random_params(rng, m):
    idx = [int(rng.integers(0, 128)) for _ in range(4)]
    level = [int(rng.integers(0, 29)) for _ in range(4)]
    voiced = [bool(rng.integers(2)) for _ in range(4)]
    cells = [tuple(int(rng.integers(n)) for n in m.shape) for _ in range(4)]
    cells[1] = (cells[1][0], cells[1][1], (cells[1][2] & ~4) | (cells[0][2] & 4))   # Q bit 2 shared by slots 0 and 1
    return idx, level, voiced, cells


def test_masks_move_exactly_the_documented_fields(model):
    rules, rng = SlotRules(model), np.random.default_rng(3)
    for _ in range(50):
        idx, level, voiced, cells = random_params(rng, model)
        radio = model.unpack(rules.to_radio(model.pack(idx, level, voiced, cells)))
        assert radio["valid"]
        assert list(radio["idx"]) == [idx[0], idx[1] ^ 102, idx[2] ^ 8, idx[3] ^ 9]
        assert list(radio["level"]) == [level[0], level[1], level[2], level[3] ^ 28]
        assert list(radio["voiced"]) == [voiced[0], voiced[1], voiced[2], not voiced[3]]
        assert [(int(a), int(r), int(q)) for a, r, q in zip(radio["A"], radio["R"], radio["Q"])] == cells


def test_to_uniform_undoes_to_radio_and_keeps_the_checks(model):
    rules, rng = SlotRules(model), np.random.default_rng(4)
    for _ in range(50):
        payload = model.pack(*random_params(rng, model))
        radio = rules.to_radio(payload)
        assert model.check_ok(model.bits(radio))
        back = model.unpack(rules.to_uniform(radio))
        original = model.unpack(payload)
        assert back["valid"] and all(list(back[k]) == list(original[k]) for k in ("idx", "level", "voiced", "A", "R", "Q"))


def test_the_radios_idle_packet_reads_alike_in_all_four_slots(model):
    rules = SlotRules(model)
    idle = model.unpack(RADIO_IDLE)
    assert list(idle["idx"]) == [3, 101, 11, 10]                       # as received: four different pitches
    uniform = model.unpack(rules.to_uniform(RADIO_IDLE))
    assert uniform["valid"] and list(uniform["idx"]) == [3, 3, 3, 3]
    assert list(uniform["level"]) == [30, 31, 30, 31]
    # and the model's own quiet packet becomes the radio's idle pitch pattern
    assert list(model.unpack(rules.to_radio(model.quiet_payload))["idx"]) == [3, 101, 11, 10]


def test_a_packet_that_fails_its_checks_is_left_unchanged(model):
    rules = SlotRules(model)
    broken = bytearray(RADIO_IDLE)
    broken[0] ^= 0x01
    assert not model.check_ok(model.bits(bytes(broken)))
    assert rules.to_uniform(bytes(broken)) == bytes(broken)


def test_option_is_off_by_default_and_changes_what_the_synthesis_reads(model, monkeypatch):
    assert native.slot_rules() is False and native.slot_rules({"ralcwi_slot_rules": 1}) is False
    assert native.slot_rules({"ralcwi_slot_rules": True}) is True
    rules, rng = SlotRules(model), np.random.default_rng(5)
    payloads = [model.pack(*random_params(rng, model)) for _ in range(6)]
    radio_packets = [rules.to_radio(p) for p in payloads]

    def run(options, packets):
        decoder = native.IndependentRalcwi({"ralcwi_fec": False, **options})
        pcm = [decoder.feed(p) for p in packets] + [decoder.finish()]
        assert decoder.last_valid
        return np.concatenate(pcm), decoder

    with_rules, d1 = run({"ralcwi_slot_rules": True}, radio_packets)
    reference, _ = run({}, payloads)                          # the model's own packets, no rules
    without, _ = run({}, radio_packets)                       # the same radio packets read the old way
    assert np.array_equal(with_rules, reference)               # rules on = the radio's packets read as the model's own
    assert not np.array_equal(without, reference)              # rules off: slots 1 and 3 are misread
    assert d1.metadata["packets"] == 6 and d1.metadata["valid"] == 6
