# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""STD-T99 (TOKUDER): frame parsing against the ARIB 4.1-E1 test 1-1 / 6-1 data, the TCH code,
the reception plan (profile 受信方式) and the live decoder's bookkeeping (a fake worker)."""
import numpy as np
import pytest

from core.protocol import t99
from core.protocol.tokuder_fec import encode48, frames_to_info48, info48, soft_decode
from core.rf import channel_plan, reception_plan

TC1 = "2DB4CFDB160020A47FA794651F9408022ED5"
TC2 = "AFBCED37BC08082C578F946F1D16282AACFF"
SACCH = ["8572F4D90576A4E", "944314EE1713A21", "20F120AD9EC4FEA", "019AE63E03D134A"]
END = ("DF7F0040A28EAD91304" "3C3D4083D22B1F789B854912247C299627F3" "B0A4360EF8EAE0F803247AD0B2050B01B8E1")


def unhex(text):
    return [int(bit) for digit in text.replace(" ", "") for bit in f"{int(digit, 16):04b}"]


def pn9(count=182):
    reg, out = 0x0E4, []
    for _ in range(count):
        out.append(reg & 1)
        reg = (reg >> 1) | ((((reg >> 0) ^ (reg >> 4)) & 1) << 8)
    return out


def air_frame(body_hex):
    """SW + the body as published (whitened), dewhitened like the protocol service delivers it."""
    body = unhex(body_hex)
    for index, bit in enumerate(pn9()):
        body[2 * index] ^= bit
    return np.array(unhex("CDF59") + body, np.uint8)


def test_voice_call_identity_from_the_standard_test_signal():
    info = t99.CallInfo()
    for sacch in SACCH:
        frame = t99.parse(air_frame("D5DF" + sacch + TC1 + TC2))
        assert frame.voice and frame.sacch.crc_ok and all(slot is not None for slot in frame.tch)
        info.sacch(frame.sacch, frame.sacch_mode)
    assert (info.source, info.destination, info.codec) == ("127-0123456", "個別 127-0000654", 0)
    assert info.group == 0 and info.kind == t99.KIND_INDIVIDUAL


def test_end_of_call_is_control_only_and_marks_the_call_ended():
    frame = t99.parse(air_frame(END))
    assert frame.control_only and not frame.voice and [c.crc_ok for c in frame.facch] == [True, True]
    info = t99.CallInfo()
    for coded in frame.facch:
        info.facch(coded)
    assert info.ended and info.source == "127-0123456"


def test_caller_name_needs_its_crc():
    assert t99.crc32(bytes.fromhex("96B390FC8E8E8CB14E6F2E39")) == 0xA7238A1C
    info = t99.CallInfo()
    info.message(unhex("0D96B390FC8E8E8CB100"))
    assert info.name == ""                              # one half is not a name
    info.message(unhex("8D4E6F2E39A7238A1C00"))
    assert info.name == "無線試験No.9"
    bad = t99.CallInfo()
    bad.message(unhex("0D96B390FC8E8E8CB100"))
    bad.message(unhex("8D4E6F2E39A7238A1D00"))          # CRC off by one
    assert bad.name == ""


def test_group_and_broadcast_destinations():
    info = t99.CallInfo()
    info.kind, info.group = t99.KIND_GROUP, 3
    info._refresh_destination()
    assert info.destination == "グループ 03"
    info.group = 0
    info._refresh_destination()
    assert info.destination == "一斉"
    info.group = None
    info._refresh_destination()
    assert info.destination == "グループ番号未取得"


def test_tch_code_round_trip_and_correction():
    rng = np.random.default_rng(5)
    voice = rng.integers(0, 2, (50, 48)).astype(np.uint8)
    frames = encode48(voice)
    assert np.array_equal(info48(frames), voice)
    noisy = frames.copy()
    for row in noisy:                                    # 3 errors in each Golay word
        row[rng.choice(np.arange(0, 72, 3), 3, replace=False)] ^= 1
        row[rng.choice(np.arange(1, 72, 3), 3, replace=False)] ^= 1
    decoded, distance = frames_to_info48(noisy)
    assert np.array_equal(decoded, voice) and distance.max() == 3
    fixed, _ = soft_decode(np.where(frames > 0, 5.0, -5.0))
    assert np.array_equal(fixed, frames)


def test_t99_bands_and_frequencies():
    bands = {band.key: band for band in channel_plan.BANDS}
    assert bands["t99_142"].channels[0].frequency_hz == 142_934_375
    assert bands["t99_146"].channels[-1].frequency_hz == 146_984_375      # CH18, the calling channel
    assert bands["t99_146"].channels[-1].note == "呼出"
    assert [info.channel_number for info in bands["t99_146"].channels] == list(range(10, 19))
    assert bands["t99_142"].voice_codec == "tokuder" and bands["351"].voice_codec == "auto"
    assert channel_plan.is_t99_frequency(146_984_375) and not channel_plan.is_t99_frequency(351_200_000)
    assert not channel_plan.call_stat_verified(146_984_375)


def test_reception_plan_levels(tmp_path):
    plan = reception_plan.parse({"codec": "ralcwi", "t99_142": {"codec": "tokuder", "modulation": "4fsk"},
                                 "taxi450": {"modulation": "pi4qpsk"}})
    bands = {band.key: band for band in channel_plan.BANDS}
    assert reception_plan.resolve(plan, bands["351"]).codec == "ralcwi"                 # profile default
    assert reception_plan.resolve(plan, bands["t99_142"]).codec_source == "プロファイル（帯域別）"
    assert reception_plan.resolve(plan, bands["taxi450"]).modulation == "pi4qpsk"
    empty = reception_plan.parse(None)
    assert reception_plan.resolve(empty, bands["t99_146"]).codec == "tokuder"           # the band's definition
    assert reception_plan.resolve(empty, bands["351"]).codec == "auto"
    assert reception_plan.resolve(empty, None, 142_940_625).codec == "tokuder"          # a user band on a T99 channel
    for bad in ({"codec": "mp3"}, {"voice": "x"}, {"t99_142": {"modulation": "am"}}):
        with pytest.raises(ValueError):
            reception_plan.parse(bad)


def test_profile_round_trip_keeps_the_profile_loadable(tmp_path):
    from core.rf.backend_config import load_config_file
    profile = tmp_path / "p.toml"
    profile.write_text("[sdr]\ndriver = 'rtlsdr'\n\n[channelizer]\nnum_channels = 97\n", encoding="utf-8")
    reception_plan.write(profile, "t99_146", "codec", "tokuder")
    reception_plan.write(profile, "", "modulation", "4fsk")
    reception_plan.write(profile, "351", "codec", "ralcwi")
    plan = reception_plan.load(profile)
    assert plan.default.modulation == "4fsk" and plan.band_choice("t99_146").codec == "tokuder"
    assert load_config_file(profile).sdr.driver == "rtlsdr"        # [reception] is an allowed section
    reception_plan.write(profile, "351", "codec", "auto")          # auto removes the entry
    assert reception_plan.load(profile).band_choice("351").codec == "auto"
    with pytest.raises(ValueError):
        reception_plan.write(profile, "nope", "codec", "tokuder")
    overview = reception_plan.overview(str(profile), "t99_146")
    row = next(row for row in overview["bands"] if row["key"] == "t99_146")
    assert row["current"] and row["codec"] == "tokuder" and row["codec_source"] == "プロファイル（帯域別）"


def test_channel_codecs_follow_the_band_and_profile(tmp_path):
    profile = tmp_path / "p.toml"
    profile.write_text("[sdr]\ndriver = 'rtlsdr'\n", encoding="utf-8")
    codecs = reception_plan.channel_codecs(["--config", str(profile), "--band", "t99_146"])
    assert len(codecs) == 9 and set(codecs.values()) == {"tokuder"}
    assert set(reception_plan.channel_codecs(["--config", str(profile), "--band", "351"]).values()) == {"auto"}
    reception_plan.write(profile, "351", "codec", "ralcwi")
    assert set(reception_plan.channel_codecs(["--config", str(profile), "--band", "351"]).values()) == {"ralcwi"}
    assert reception_plan.channel_codec({"channel_codecs": {"3": "ralcwi"}}, 3) == "ralcwi"
    assert reception_plan.channel_codec({"frequencies": {"1": 146_984_375}}, 1) == "tokuder"
    assert reception_plan.channel_codec({}, 1) == "auto"


class FakeWorker:
    """Returns 160 samples per frame pushed, so intervals' lengths can be checked."""

    def __init__(self):
        self.calls = {}
        self.pushed = []

    def push(self, call, info48_rows, final):
        self.pushed.append((call, len(info48_rows), final))
        return np.ones(160 * len(info48_rows), np.int16)

    def forget(self, call):
        pass

    def alive(self):
        return True

    def close(self):
        pass


def _packet(channel, frame_bits, missed=0):
    from ipc.message_schema import VoiceBurstPacket
    hex_text = int("".join(map(str, frame_bits)), 2).to_bytes(48, "big").hex()
    return VoiceBurstPacket(1, channel, 0, 0, 0, 1, bytes(36), {"frame_dw_hex": hex_text, "missed": missed})


def test_live_tokuder_keeps_time_across_lost_frames_and_flushes_at_the_end():
    import time
    from core.audio import tokuder_live
    worker = FakeWorker()
    live = tokuder_live.LiveTokuder(tokuder_live.Decoder(lambda: worker))
    voice = air_frame("D5DF" + SACCH[0] + TC1 + TC2)
    end = air_frame(END)
    now = 100.0
    heard = [live.feed(_packet(2, voice), now)[0],
             live.feed(_packet(2, voice, missed=2), now + 0.2)[0],   # two lost RF frames are filled, not skipped
             live.feed(_packet(2, end), now + 0.3)[0]]               # end of call flushes (and waits for the tail)
    deadline = time.time() + 5
    while time.time() < deadline and not any(final for _, _, final in worker.pushed):
        time.sleep(0.01)
    assert sum(count for _, count, _ in worker.pushed) == 4 * 4        # 4 RF frames: 1 + 2 lost + 1
    assert any(final for _, _, final in worker.pushed)
    pcm = np.concatenate([*heard, live.decoder.take(2)])
    assert len(pcm) == 160 * 16
    assert "127-0123456" in live.status(2) or live.channels.get(2) is None
