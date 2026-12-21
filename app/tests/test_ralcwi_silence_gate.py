# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np

from core.audio import ralcwi_codec
from core.audio.ralcwi_silence_gate import FADE, SLOT, SilenceGate
from core.audio.ralcwi_slot_rules import SlotRules

model = ralcwi_codec.require().load_model()


def packet(levels):
    """A packet whose slot levels (library convention) are `levels`, converted to the radio's slot convention."""
    payload = model.pack([44]*4, levels, [True]*4, [(3, 3, 3)]*4)
    return SlotRules(model).to_radio(payload)


def loud():
    return (np.sin(np.arange(4*SLOT)*0.3)*3000).astype(np.int16)


def test_silent_slots_use_the_radios_level_convention():
    gate = SilenceGate(model)
    assert gate.silent_slots(packet([8, 30, 31, 12])) == [False, True, True, False]
    assert gate.silent_slots(packet([30, 30, 30, 30])) == [True]*4


def test_idle_run_is_muted_after_its_first_slot():
    gate = SilenceGate(model)
    first = gate.apply(loud(), packet([8, 8, 8, 8]))
    assert np.array_equal(first, loud())
    out = gate.apply(loud(), packet([30, 30, 30, 30]))      # first silent slot keeps the decay, then it fades out
    assert np.abs(out[:SLOT]).max() > 0
    assert not out[SLOT+FADE:].any()
    again = gate.apply(loud(), packet([30, 30, 30, 30]))
    assert not again[FADE:].any()


def test_speech_after_silence_is_restored_without_a_click():
    gate = SilenceGate(model)
    gate.apply(loud(), packet([30, 30, 30, 30])); gate.apply(loud(), packet([30, 30, 30, 30]))
    out = gate.apply(loud(), packet([8, 8, 8, 8]))
    assert np.array_equal(out[FADE+2:], loud()[FADE+2:])
    steps = np.abs(np.diff(out[:FADE+2].astype(int)))
    assert steps.max() < 1500


def test_lost_packet_is_muted_only_inside_a_silent_run():
    gate = SilenceGate(model)
    assert np.array_equal(gate.apply(loud(), None), loud())
    gate.apply(loud(), packet([30, 30, 30, 30])); gate.apply(loud(), packet([30, 30, 30, 30]))
    assert not gate.apply(loud(), None)[FADE:].any()


def test_packet_ripple_lifts_the_notch_and_leaves_silent_packets_alone():
    from core.audio.ralcwi_silence_gate import PacketRipple
    ripple = PacketRipple(model)
    x = loud()
    out = ripple.apply(x, packet([8, 8, 8, 8]))
    assert len(out) == len(x) and not np.array_equal(out, x)
    assert np.abs(out[2*40:6*40]).max() > np.abs(x[2*40:6*40]).max()      # the 10-30 ms notch is lifted
    assert np.abs(out[10*40:14*40]).max() < np.abs(x[10*40:14*40]).max()  # the loud part is lowered
    quiet = packet([30, 30, 30, 30])
    assert np.array_equal(ripple.apply(x, quiet), x) and np.array_equal(ripple.apply(x, None), x)
