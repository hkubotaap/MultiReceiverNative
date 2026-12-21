# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""NativePlayback (C, native_ui/src/playback_core.c) against VoicePlayback, step by step."""
import random

import numpy as np
import pytest

from core.audio import native_playback
from core.audio.independent_ambe import _load as ambe2_module
from core.audio.voice_playback import INITIAL_SPEECH_AGC_GAIN, VoicePlayback
from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket

needs_native = pytest.mark.skipif(not native_playback.available(), reason='Build the native UI first')

OPTION_SETS = [
    {},
    {"speaker_agc": False},
    {"listen_preserve_audio": True},
    {"pitch_plc": False},
    {"crc_concealment": False, "pitch_plc": False},
    {"playback_quality_min_percent": 70},
    {"noise_suppression": False, "soft_voice_fec": False},
    {"ambe_high_band_shelf": False, "agc_target_db": -15, "agc_speed": "fast"},
    {"rich_undefined_as_voice": True, "crc_min_percent": 50},
]


def codeword_blocks(rng, count, flips):
    bitio = ambe2_module().bitio
    blocks, softs = [], []
    for _ in range(count):
        u = [rng.getrandbits(12), rng.getrandbits(12), rng.getrandbits(11), rng.getrandbits(14)]
        code = bytes(bitio.c_to_dibit36(bitio.encode_u(u)))
        raw = bytearray(code)
        for bit in rng.sample(range(72), flips()):
            raw[bit >> 3] ^= 0x80 >> (bit & 7)
        blocks.append(bytes(raw))
        softs.append(code)
    return blocks, softs


def stream(rng, length):
    """A call: voice-like codewords with occasional errors, gaps, data bursts and soft codewords."""
    packets = []
    for index in range(length):
        blocks, softs = codeword_blocks(rng, 4, lambda: rng.choice([0] * 12 + [1, 2, 3, 5, 9]))
        if rng.random() < .05:
            blocks = [bytes(rng.getrandbits(8) for _ in range(9)) for _ in range(4)]
        quality = {"crc_ok": rng.random() < .9, "parity_ok": rng.random() < .95,
                   "mode": rng.choice([3, 3, 3, 3, 0, 1, 2, 5]), "missed": rng.choice([0] * 14 + [1, 2, 7])}
        if rng.random() < .3:
            quality["soft_fec"] = {"blocks": b"".join(softs).hex(),
                                   "errors": [[rng.randrange(0, 3), rng.randrange(0, 7)] for _ in range(4)]}
        if rng.random() < .2:
            quality["sacch"] = {"MsgType": rng.choice([0, 1, 2, 3])}
        if rng.random() < .05:
            del quality["missed"]
        call_stat = 1 if rng.random() < .3 else 0
        packets.append(VoiceBurstPacket(index, 1, call_stat, 0, index, VOICE_FORMAT_RAW_3600, b"".join(blocks), quality))
    return packets


def run(decoder, packets, keys, options, conceal_every):
    out = []
    for index, packet in enumerate(packets):
        if conceal_every and index % conceal_every == 3:
            pcm = decoder.conceal_missing(1 + index % 3, options)
            out.append(("conceal", np.asarray(pcm).tobytes(), decoder.secret))
        pcm, payloads = decoder.decode(packet, keys[index], options)
        out.append((np.asarray(pcm, np.int16).tobytes(), [bytes(p) for p in payloads], list(decoder.recording_actions),
                    decoder.last_reason, decoder.secret, decoder.upsample(pcm, 6, index % 2 == 0)))
    return out


@needs_native
@pytest.mark.parametrize("options", OPTION_SETS)
def test_native_playback_matches_voice_playback(options):
    rng = random.Random(hash(str(sorted(options.items()))) & 0xffff)
    for case in range(4):
        packets = stream(rng, 160)
        plain_key = rng.choice([0, 0, 301])
        keys = [plain_key if i < 80 else rng.choice([plain_key, 328045, 0]) for i in range(len(packets))]
        conceal_every = rng.choice([0, 9])
        secret = rng.choice([None, True, False])
        reference, native = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN), native_playback.NativePlayback(INITIAL_SPEECH_AGC_GAIN)
        reference.secret = native.secret = secret
        expected = run(reference, packets, keys, options, conceal_every)
        got = run(native, packets, keys, options, conceal_every)
        assert len(got) == len(expected)
        for step, (a, b) in enumerate(zip(got, expected)):
            assert a == b, (case, step, a[3:5] if len(a) > 4 else a, b[3:5] if len(b) > 4 else b)
        reference.close()
        native.close()


@needs_native
def test_native_playback_refuses_what_it_does_not_take():
    good = stream(random.Random(1), 1)[0]
    assert native_playback.supports_packet(good)
    for change in ({"codec": "RALCWI"}, {"mode": True}, {"missed": -1}, {"missed": 1.0}, {"sacch": "x"}):
        packet = VoiceBurstPacket(0, 1, 0, 0, 0, VOICE_FORMAT_RAW_3600, good.payload, {**good.quality, **change})
        assert not native_playback.supports_packet(packet), change
    assert native_playback.option_values({"playback_engine": "koeori-c"}) is None


@needs_native
@pytest.mark.parametrize("handoff", [False, True])
@pytest.mark.parametrize("options", [{}, {"speaker_agc": False}, {"pitch_plc": False, "playback_quality_min_percent": 60}])
def test_repair_uses_native_playback_and_writes_the_same_files(tmp_path, monkeypatch, options, handoff):
    import json
    import shutil
    from core.audio import repair_execution
    from core.audio.recording_repair import repair_key_waiting_wav
    from core.audio.repair_packet import builder
    from test_repair_output_native import make_recording
    outputs = {}
    for mode in ("native", "reference"):
        folder = tmp_path / mode
        folder.mkdir()
        paths = make_recording(folder, frames=60)
        rows = [json.loads(line) for line in paths[1].read_text(encoding="utf-8").splitlines()]
        for index, row in enumerate(rows[1:]):   # some gaps, errors and data bursts in the metadata
            row["missed"] = (0, 0, 0, 2, 0, 1)[index % 6]
            row["rich"]["parityOK"] = index % 11 != 5
            row["rich"]["M"] = 3 if index % 13 else 0
            if handoff and index == 33:
                row["rich"]["M"] = 3.0   # not taken by the C core: the call continues on VoicePlayback
        paths[1].write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        if mode == "native":
            assert repair_execution.native_decoder() is not None
            if not handoff:   # every frame goes through the C frame API from the C repair loop
                monkeypatch.setattr(native_playback.NativePlayback, "decode",
                                    lambda *args, **kwargs: pytest.fail("Python decode used"))
        else:
            monkeypatch.undo()
            monkeypatch.setattr(repair_execution, "native_decoder", lambda *args: None)
        assert repair_key_waiting_wav(*paths, 12345, options)
        outputs[mode] = [paths[1].read_bytes(), paths[2].read_bytes()]
    assert outputs["native"] == outputs["reference"]


def live_step(decoder, packet, key, options, index):
    """One burst as the live service handles it: AGC segments, the secret from trusted control, the decode, the
    lost-burst fill, the reception and CRC values it publishes, and the speaker upsampling."""
    if index % 17 == 5:
        decoder.agc.new_segment()
    if index % 23 == 7:
        decoder.secret = packet.call_stat == 1
    gain_before = decoder.agc.gain
    pcm, payloads = decoder.decode(packet, key, options)
    missed = int((packet.quality or {}).get("missed", 0) or 0)
    fill = np.asarray(decoder.conceal_missing(min(missed, 12), options)).tobytes() if missed else b""
    snapshot = {name: value for name, value in decoder.reception.snapshot().items()
                if name not in ("session", "started", "updated")}
    return (np.asarray(pcm, np.int16).tobytes(), [bytes(p) for p in payloads], list(decoder.recording_actions),
            decoder.last_reason, decoder.secret, gain_before, decoder.agc.gain, list(decoder.crc_window), snapshot,
            decoder.reception.short_percent, decoder.reception.revision, fill,
            decoder.upsample(pcm, 6, index % 2 == 0))


def compare_live(reference, live, packets, keys, options_at, start=0):
    for index in range(start, len(packets)):
        expected = live_step(reference, packets[index], keys[index], options_at(index), index)
        got = live_step(live, packets[index], keys[index], options_at(index), index)
        assert got == expected, (index, [i for i, (a, b) in enumerate(zip(got, expected)) if a != b])


@needs_native
@pytest.mark.parametrize("options", OPTION_SETS)
def test_live_playback_matches_voice_playback(options):
    rng = random.Random(hash(str(sorted(options.items()))) & 0xffff ^ 0x5a5a)
    for _case in range(3):
        packets = stream(rng, 160)
        plain_key = rng.choice([0, 301])
        keys = [plain_key if i < 80 else rng.choice([plain_key, 328045, 0]) for i in range(len(packets))]
        reference = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN)
        live = native_playback.LivePlayback(INITIAL_SPEECH_AGC_GAIN)
        assert live.native
        compare_live(reference, live, packets, keys, lambda index: options)
        assert live.native


@needs_native
@pytest.mark.parametrize("cut", [1, 9, 40, 77, 130])
def test_handoff_continues_the_call_identically(cut):
    rng = random.Random(cut)
    packets = stream(rng, 160)
    keys = [301 if i % 50 < 40 else 0 for i in range(len(packets))]
    options = {"playback_quality_min_percent": 40}
    reference, native = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN), native_playback.NativePlayback(INITIAL_SPEECH_AGC_GAIN)
    for index in range(cut):
        assert live_step(native, packets[index], keys[index], options, index) == \
            live_step(reference, packets[index], keys[index], options, index)
    handed = native.handoff()
    native.close()
    assert type(handed) is VoicePlayback
    compare_live(reference, handed, packets, keys, lambda index: options, start=cut)


@needs_native
def test_live_playback_hands_off_what_it_does_not_take():
    rng = random.Random(7)
    packets = stream(rng, 120)
    import dataclasses
    packets[50] = dataclasses.replace(packets[50], quality={**packets[50].quality, "mode": True})
    keys = [301] * len(packets)
    reference = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN)
    live = native_playback.LivePlayback(INITIAL_SPEECH_AGC_GAIN)
    compare_live(reference, live, packets[:50], keys, lambda index: {})
    assert live.native
    compare_live(reference, live, packets, keys, lambda index: {}, start=50)
    assert not live.native

    # A playback engine switched during the call: VoicePlayback from then on, with the call's state.
    packets = stream(rng, 120)
    reference = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN)
    live = native_playback.LivePlayback(INITIAL_SPEECH_AGC_GAIN)
    options_at = lambda index: {"playback_engine": "independent-c"} if 60 <= index < 90 else {}
    compare_live(reference, live, packets, keys, options_at)
    assert not live.native


@needs_native
def test_closed_decoder_stays_usable_as_voice_playback():
    """The audio service closes an idle call's decoder and may use it again (secret, AGC gain, decode)."""
    rng = random.Random(11)
    packets = stream(rng, 120)
    keys = [301] * len(packets)
    reference = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN)
    live = native_playback.LivePlayback(INITIAL_SPEECH_AGC_GAIN)
    for start, stop in ((0, 40), (40, 41), (41, 90), (90, 120)):
        compare_live(reference, live, packets[:stop], keys, lambda index: {}, start=start)
        reference.close()
        live.close()
        assert live.secret == reference.secret and live.agc.gain == reference.agc.gain
    handed = native_playback.NativePlayback(INITIAL_SPEECH_AGC_GAIN)
    handed.close()
    handed.handoff().close()


class _Odd(int):
    pass


def odd_qualities(rng, base):
    """Variations of a quality dict with the value types the reference treats specially."""
    values = {
        "mode": [3, 0, 1, 2, 4, -1, 2**31, -2**31, True, 3.0, None, "3", _Odd(3)],
        "missed": [None, 0, 1, 12, -1, 2**62, 2**62 - 1, 1.0, True, "1", _Odd(1)],
        "sacch": [None, {}, {"MsgType": 0}, {"MsgType": 3}, {"MsgType": True}, {"MsgType": 1.0}, {"x": 1}, "x", []],
        "codec": ["ambe2", "ralcwi", None, 1],
        "crc_ok": [True, False, 0, 1, "", "x", None, []],
        "parity_ok": [True, False, 0, None],
        "csm": [None, "", "ABC", 12],
        "soft_fec": [None, {}, "x", {"blocks": "zz", "errors": []}, {"blocks": base["soft"], "errors": [[0, 1]] * 4},
                     {"blocks": base["soft"], "errors": [(0, 1)] * 4}, {"blocks": base["soft"], "errors": [[0, 1]] * 3},
                     {"blocks": base["soft"], "errors": [[0, 1, 2]] * 4}, {"blocks": base["soft"], "errors": [[0, 2**62]] * 4},
                     {"blocks": base["soft"], "errors": [[0, 1.0]] * 4}, {"blocks": base["soft"][:-2], "errors": [[0, 1]] * 4},
                     {"blocks": " " + base["soft"], "errors": [[0, 1]] * 4}, {"errors": [[0, 1]] * 4},
                     {"blocks": base["soft"]}, {"blocks": 5, "errors": []}],
    }
    for _ in range(600):
        quality = {}
        for name, choices in values.items():
            if rng.random() < .6:
                quality[name] = rng.choice(choices)
        yield quality


@needs_native
def test_packet_values_in_c_match_the_reference():
    import dataclasses
    rng = random.Random(3)
    good = stream(rng, 1)[0]
    base = {"soft": bytes(range(36)).hex()}
    checked = native_seen = 0
    for quality in odd_qualities(rng, base):
        for packet in (dataclasses.replace(good, quality=quality),
                       dataclasses.replace(good, quality=quality or None),
                       dataclasses.replace(good, quality=quality, call_stat=rng.choice([0, 1, True, 2**40, 1.0])),
                       dataclasses.replace(good, quality=quality, payload_format=rng.choice([1, 2, 1.0, True])),
                       dataclasses.replace(good, quality=quality, payload=rng.choice([good.payload, good.payload[:35],
                                                                                    bytearray(good.payload)]))):
            try:
                expected = ("value", native_playback._reference_packet_values(packet))
            except Exception as exc:   # noqa: BLE001 - the same exception type is required
                expected = ("error", type(exc))
            try:
                got = ("value", native_playback.packet_values(packet))
            except Exception as exc:   # noqa: BLE001
                got = ("error", type(exc))
            assert got == expected, (packet, got, expected)
            native_seen += native_playback._bound().playback_packet_values(packet) is not NotImplemented
            checked += 1
    assert native_seen > checked // 2   # most of them are read in C, not handed back
