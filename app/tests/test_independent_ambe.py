# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The "independent_ambe2" option: VoicePlayback driving the user's own AMBE+2 codec."""
from pathlib import Path

import numpy as np
import pytest

from core.audio import independent_ambe
from core.audio.ambe_adapter import fec_demod_with_errors
from core.audio.voice_playback import VoicePlayback
from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket

pytestmark = pytest.mark.skipif(not independent_ambe.available(),
                                reason=f"ambe2 not importable: {independent_ambe.load_error()}")

CAPTURE = (Path(__file__).resolve().parents[2] / "data" / "codec_test"
           / "20261006_115636_3R-CH30" / "ambe3600x2450_72bit.bin")
ON = {"independent_ambe2": True, "speaker_agc": False}


def _blocks():
    if not CAPTURE.exists():
        pytest.skip("CH30 codec_test capture not present")
    raw = CAPTURE.read_bytes()
    return [raw[i:i + 9] for i in range(0, len(raw), 9)]


def _packet(index, blocks, missed=0, call_stat=0):
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3, "missed": missed}
    return VoiceBurstPacket(index, 1, call_stat, 0, index, VOICE_FORMAT_RAW_3600, b"".join(blocks), quality)


def _direct(blocks, missing_before=None):
    """The codec on its own: frames in order, optional missing frames before index k."""
    codec = independent_ambe.IndependentAmbe()
    out = []
    for k, block in enumerate(blocks):
        if missing_before and k in missing_before:
            out.append(codec.missing(missing_before[k]))
        out.append(codec.decode_raw(block)[0])
    return np.concatenate(out)


def test_plain_call_matches_codec():
    blocks = _blocks()[:40]
    playback = VoicePlayback()
    pcm = np.concatenate([playback.decode(_packet(n, blocks[4 * n:4 * n + 4]), 0, ON)[0] for n in range(10)])
    assert playback.ambe2 is not None
    assert np.array_equal(pcm, _direct(blocks))


def test_engine_is_always_used():
    # mbelib is gone: the independent decoder is created and used unconditionally.
    playback = VoicePlayback()
    playback.decode(_packet(0, _blocks()[:4]), 0, {"speaker_agc": False})
    assert playback.ambe2 is not None


def test_lost_bursts_feed_codec_before_next_burst_live_order():
    blocks = _blocks()[:16]
    playback = VoicePlayback()
    first, _ = playback.decode(_packet(0, blocks[:4]), 0, ON)
    second, _ = playback.decode(_packet(1, blocks[4:8], missed=1), 0, ON)
    fill = playback.conceal_missing(1, ON)            # live: called after decode()
    assert len(fill) == 640
    assert playback.ambe2.decoder.state.frame_index == 12
    want = _direct(blocks[:8], missing_before={4: 4})
    assert np.array_equal(np.concatenate([first, fill, second]), want)


def test_lost_bursts_offline_order_not_fed_twice():
    blocks = _blocks()[:8]
    playback = VoicePlayback()
    first, _ = playback.decode(_packet(0, blocks[:4]), 0, ON)
    fill = playback.conceal_missing(1, ON)            # offline render: called before decode()
    second, _ = playback.decode(_packet(1, blocks[4:8], missed=1), 0, ON)
    assert playback.ambe2.decoder.state.frame_index == 12
    assert np.array_equal(np.concatenate([first, fill, second]), _direct(blocks, missing_before={4: 4}))


def test_secret_path_uses_hard_quality_of_raw_block():
    """decode_info(T49 of a block, block) equals decode_raw(block): same bits and quality."""
    blocks = _blocks()
    a, b = independent_ambe.IndependentAmbe(), independent_ambe.IndependentAmbe()
    for block in blocks:                               # includes the invalid tail frames
        t49 = fec_demod_with_errors(block).payload
        pa, act_a = a.decode_raw(block)
        pb, act_b = b.decode_info(t49, block)
        assert act_a == act_b
        assert np.array_equal(pa, pb)


def test_unusable_frame_becomes_missing():
    codec = independent_ambe.IndependentAmbe()
    pcm, action = codec.decode_raw(b"\x00" * 8)         # wrong length: INPUT_INVALID
    assert (len(pcm), action, codec.input_errors) == (160, "REPEAT", 1)


def test_post_decode_codec_plain_chunked_equals_whole():
    from post_decode import IndependentCodec, decode_to_pcm
    blocks = _blocks()
    frames = [blocks[i:i + 4] for i in range(0, len(blocks), 4)]
    whole = decode_to_pcm(frames, 0, IndependentCodec())
    codec = IndependentCodec()                         # key_tool decodes ~2 s chunks with one codec
    chunked = [s for i in range(0, len(frames), 32) for s in decode_to_pcm(frames[i:i + 32], 0, codec)]
    assert len(whole) == 360 * 160
    assert whole == chunked
    assert np.array_equal(np.array(whole, dtype=np.int16), _direct(blocks))


def test_post_decode_codec_secret_path():
    """Keyed decode = descrambled T49 + hard quality of the raw block, frame by frame."""
    from core.audio.ambe_adapter import fec_demod_to_2450_payload
    from core.crypto.pn_sequence import generate_pn_sequence_196
    from core.crypto.secret_voice import descramble_burst
    from post_decode import IndependentCodec, decode_to_pcm
    blocks = _blocks()[:40]
    frames = [blocks[i:i + 4] for i in range(0, len(blocks), 4)]
    got = decode_to_pcm(frames, 1234, IndependentCodec())
    pn = generate_pn_sequence_196(1234)
    ref, want = independent_ambe.IndependentAmbe(), []
    for fb in frames:
        for d7, p9 in zip(descramble_burst([fec_demod_to_2450_payload(b) for b in fb], pn), fb):
            assert fec_demod_to_2450_payload(p9) == fec_demod_with_errors(p9).payload
            want.extend(ref.decode_info(d7, p9)[0].tolist())
    assert got == want and len(got) == 40 * 160


def _frames():
    blocks = _blocks()
    return [blocks[i:i + 4] for i in range(0, len(blocks), 4)]


def test_pitch_continuity_separates_right_and_wrong_key():
    """CH30 is a plain call: key 0 is right, any key > 0 scrambles the parameters."""
    pytest.importorskip("key_tool")
    from key_tool import SPEECH_MIN_PAIRS, SPEECH_OK, speech_likeness
    right, pairs = speech_likeness(_frames(), 0)
    assert pairs >= SPEECH_MIN_PAIRS and right >= SPEECH_OK
    for key in (777, 12320, 31000):
        wrong, pairs = speech_likeness(_frames(), key)
        assert wrong < SPEECH_OK, key


def test_pitch_continuity_counts_adjacent_voice_pairs_only():
    from post_decode import pitch_continuity
    v = lambda b0: {"action": "VOICE", "b": (b0,)}
    metas = [v(50), v(52), {"action": "REPEAT"}, v(10), v(90), v(91), None, v(91)]
    assert pitch_continuity(metas) == (2 / 3, 3)      # (50,52) ok, (10,90) jump, (90,91) ok
    assert pitch_continuity([]) == (0.0, 0)


def test_verify_candidates_reorders_by_likeness(monkeypatch):
    pytest.importorskip("key_tool")
    import key_tool
    values = {11: (0.10, 40), 22: (0.65, 40), 33: (0.90, 3), 44: (0.50, 40)}
    monkeypatch.setattr(key_tool, "speech_likeness", lambda frames, key: values[key])
    seen = []
    out = key_tool.verify_candidates([], [(11, .9, 2.0), (22, .8, 1.0), (33, .7, .5), (44, .6, .1)],
                                     progress=lambda i, n: seen.append((i, n)))
    assert [c[0] for c in out] == [22, 44, 11, 33]     # 33 has too few pairs: not judged, last
    assert out[0] == (22, .8, 1.0, 0.65) and out[-1][3] is None
    assert seen == [(0, 4), (1, 4), (2, 4), (3, 4)]


def test_c_backend_matches_python_reference(monkeypatch):
    """Explicit reference C must retain the Python reference waveform."""
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", "c")
    if independent_ambe.backend() != "c":
        pytest.skip("C port not built")
    blocks = _blocks()
    fast = independent_ambe.IndependentAmbe()
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", "python")
    ref = independent_ambe.IndependentAmbe()
    assert type(fast.decoder).__module__.endswith(".fast") and not type(ref.decoder).__module__.endswith(".fast")
    for block in blocks:
        a, b = fast.decode_raw(block), ref.decode_raw(block)
        assert a[1] == b[1] and np.array_equal(a[0], b[0])
    assert np.array_equal(fast.missing(8), ref.missing(8))


def _soft_blocks():
    edu = next(CAPTURE.parent.glob("orig_*.jsonl"), None)
    if edu is None:
        pytest.skip("CH30 edu log not present")
    import json
    rows = [json.loads(line) for line in edu.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r["soft_fec"] for r in rows if r.get("soft_fec")]


def _soft_packet(index, blocks, soft):
    packet = _packet(index, blocks)
    packet.quality["soft_fec"] = soft
    return packet


def test_soft_codewords_reach_the_codec():
    """With "soft_voice_fec" the codec gets the hard block plus the soft codeword."""
    blocks, soft = _blocks(), _soft_blocks()
    on = {**ON, "soft_voice_fec": True}
    playback = VoicePlayback()
    pcm = np.concatenate([playback.decode(_soft_packet(n, blocks[4 * n:4 * n + 4], soft[n]), 0, on)[0]
                          for n in range(90)])
    codec = independent_ambe.IndependentAmbe()
    want = []
    for n in range(90):
        sb = bytes.fromhex(soft[n]["blocks"])
        for k in range(4):
            want.append(codec.decode_raw(blocks[4 * n + k], sb[9 * k:9 * k + 9])[0])
    # The clean region (0..351, all good VOICE/SILENCE) passes through VoicePlayback
    # unchanged, so it matches the codec fed the same soft codewords.
    assert np.array_equal(pcm[:352 * 160], np.concatenate(want)[:352 * 160])
    assert playback.ambe2.soft_rejects == 0
    assert playback.ambe2.last_meta["quality"] == "SOFT_REPORT"


def test_soft_off_uses_hard_bits():
    blocks, soft = _blocks(), _soft_blocks()
    playback = VoicePlayback()
    playback.decode(_soft_packet(89, blocks[356:360], soft[89]), 0, {**ON, "soft_voice_fec": False})
    assert playback.ambe2.last_meta["quality"] == "HARD_REPORT"


def test_bad_soft_block_falls_back_to_hard():
    blocks = _blocks()
    codec = independent_ambe.IndependentAmbe()
    broken = bytes([blocks[0][0] ^ 0x80]) + blocks[0][1:]   # flips one bit: not a codeword
    pcm, action = codec.decode_raw(blocks[0], broken)
    assert (codec.soft_rejects, codec.last_meta["quality"], action) == (1, "HARD_REPORT", "VOICE")


def test_secret_path_soft_quality():
    blocks, soft = _blocks(), _soft_blocks()
    a, b = independent_ambe.IndependentAmbe(), independent_ambe.IndependentAmbe()
    for n in range(85, 90):
        sb = bytes.fromhex(soft[n]["blocks"])
        for k in range(4):
            raw, cw = blocks[4 * n + k], sb[9 * k:9 * k + 9]
            pa, act_a = a.decode_raw(raw, cw)
            pb, act_b = b.decode_info(fec_demod_with_errors(cw).payload, raw, cw)
            assert act_a == act_b and np.array_equal(pa, pb)
