# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""通話の区切り: 秘話／平文・UC の変化は続けて確かめてから録音を分ける(core/audio/call_boundary.py)."""
import os
import struct
import time

import numpy as np

from core.audio.call_boundary import ChangeConfirm, trusted_user_code
from core.audio.recordings import RecordingWorker
from ipc.message_schema import VoiceBurstPacket


def test_a_change_is_taken_only_after_it_repeats():
    c = ChangeConfirm()
    assert not c.observe("k", 1, 2) and c.deviating("k")
    assert c.observe("k", 1, 2) and not c.deviating("k")


def test_agreement_cancels_and_no_information_neither_counts_nor_cancels():
    c = ChangeConfirm()
    assert not c.observe("k", 1, 2)
    assert not c.observe("k", 1, 1) and not c.deviating("k")     # back to the call's value
    assert not c.observe("k", 1, 2)
    assert not c.observe("k", 1, None) and c.deviating("k")      # a CRC-failed frame says nothing
    assert c.observe("k", 1, 2)


def test_a_different_new_value_starts_counting_again_and_unknown_current_is_no_change():
    c = ChangeConfirm()
    assert not c.observe("k", 1, 2)
    assert not c.observe("k", 1, 3)                               # another value: count from 1
    assert c.observe("k", 1, 3)
    assert not c.observe("k", None, 5) and not c.deviating("k")  # nothing taken yet: nothing changes


def test_reset_drops_one_channels_doubts():
    c = ChangeConfirm()
    c.observe((1, "mode"), 1, 2)
    c.observe((2, "mode"), 1, 2)
    c.reset(1)
    assert not c.deviating((1, "mode")) and c.deviating((2, "mode"))


def test_user_code_only_from_a_trusted_frame():
    q = {"sacch": {"UserCode": 137}}
    assert trusted_user_code(q, True) == 137
    assert trusted_user_code(q, False) is None
    assert trusted_user_code({"sacch": {}}, True) is None


# ---------------------------------------------------------------------------
# RecordingWorker

PAYLOAD = bytes(range(36))


def burst(index, call_stat=1, uc=137, crc=True, csm="200000001"):
    return VoiceBurstPacket(index, 3, call_stat if crc else 0, 0, index, 1, PAYLOAD,
                            {"crc_ok": crc, "parity_ok": True, "mode": 3, "csm": csm,
                             "sacch": {"UserCode": uc, "MakerCode": 0, "CallStat": call_stat, "MsgType": 1},
                             "missed": 0})


def run(tmp_path, bursts):
    worker = RecordingWorker()
    options = {"data_dir": str(tmp_path), "frequencies": {"3": 351218750}}
    now = time.time()
    for index, packet in enumerate(bursts):
        worker.submit(packet, np.zeros(640, np.int16), options, now + index * .08)
    worker.close()
    assert worker.error is None
    raws = sorted((tmp_path / "raw").rglob("*.t98raw"))
    return [(path.read_bytes()[48], (os.path.getsize(path) - 52) // 36 + 1) for path in raws]


def test_one_frame_read_as_plain_inside_a_secret_call_does_not_split_it(tmp_path):
    states = [1, 1, 1, 0, 1, 1, 1]                  # the 4th SACCH passed its CRC by chance
    recordings = run(tmp_path, [burst(i, s) for i, s in enumerate(states)])
    assert len(recordings) == 1
    assert recordings[0][0] == 2                     # still a secret call in the header


def test_a_real_change_of_call_state_still_splits(tmp_path):
    states = [1, 1, 1, 0, 0, 0]
    recordings = run(tmp_path, [burst(i, s) for i, s in enumerate(states)])
    assert [mode for mode, _ in recordings] == [2, 1]


def test_a_failed_frame_between_two_changed_ones_does_not_hide_the_change(tmp_path):
    bursts = [burst(0, 1), burst(1, 1), burst(2, 0), burst(3, 1, crc=False), burst(4, 0), burst(5, 0)]
    assert len(run(tmp_path, bursts)) == 2


def test_a_reply_from_another_user_code_without_a_readable_csm_is_its_own_recording(tmp_path):
    bursts = [burst(i, 0, uc=137) for i in range(4)] + [burst(4 + i, 0, uc=200, csm="") for i in range(4)]
    assert len(run(tmp_path, bursts)) == 2


def test_one_misread_user_code_does_not_split(tmp_path):
    ucs = [137, 137, 137, 200, 137, 137]
    assert len(run(tmp_path, [burst(i, 0, uc=u) for i, u in enumerate(ucs)])) == 1
