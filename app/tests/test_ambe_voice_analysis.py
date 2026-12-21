# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Research traces: bit coordinates, key phase, codec state and real outputs."""
import json
from pathlib import Path

import numpy as np
import pytest

from core.analysis.ambe_voice import (AnalysisCancelled, VoiceBurst, analyse_recording,
                                     parameter_fields, parse_trial_key, serialisable)
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from vendor.ambe2 import bitio
from vendor.ambe2.decoder import Decoder
from core.analysis.ambe_voice_help import field_explanation, state_explanation


def raw_info(info=bytes(7)):
    return bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(info)))


def burst(blocks=None, **kwargs):
    return VoiceBurst(blocks or (raw_info(),) * 4, 1, 3, True, **kwargs)


def encrypted_burst(key):
    clear = [bitio.info49_to_t49(bytes(7))] * 4
    cipher = descramble_burst(clear, generate_pn_sequence_196(key))
    blocks = tuple(raw_info(bitio.t49_to_info49(t49)) for t49 in cipher)
    return burst(blocks, secret=True)


def test_zero_information_matches_the_supplied_reference_parameter_fixture():
    result = analyse_recording([burst()], 0)
    first = result["blocks"][0]
    model = first["model"]
    assert model["f0_hz"] == pytest.approx(399.768)
    assert (model["L"], model["gamma"]) == (9, -2)
    assert model["Lambda"][:3] == pytest.approx([-3.563118870316, -2.824409629794, -1.732926091576], abs=2e-11)
    assert first["meta"]["action"] == "VOICE"
    assert first["formats"]["INFO49_after_key"] == "0" * 49
    assert first["hex"]["CODE72_received"] == "00000042cc46000000"
    assert result["selected_pcm"].shape == (640,) and result["selected_pcm"].dtype == np.int16
    assert np.any(result["selected_pcm"])
    assert json.loads(json.dumps(serialisable(result), allow_nan=False))["rate"] == 8000


def test_annex_a_pitch_is_split_between_u0_and_u3_and_all_49_bits_are_mapped():
    fields = parameter_fields((0, 0, 0, 0), 2)
    assert fields[0]["info49_positions"] == [0, 1, 2, 3, 37, 38, 39]
    assert fields[0]["pn196_positions"] == [98, 99, 100, 101, 135, 136, 137]
    assert sorted(p for field in fields for p in field["info49_positions"]) == list(range(49))
    assert sorted(p for field in fields for p in field["t49_positions"]) == list(range(49))
    assert [field["width"] for field in fields] == [7, 5, 5, 9, 7, 5, 4, 4, 3]


def test_correct_key_recovers_all_four_blocks_with_their_original_pn_offsets():
    key = 16385
    encrypted = encrypted_burst(key)
    traced = analyse_recording([encrypted], 0, key)
    clear = analyse_recording([burst()], 0)
    assert [trace["pn196_range"] for trace in traced["blocks"]] == [[0, 48], [49, 97], [98, 146], [147, 195]]
    assert all(trace["formats"]["INFO49_after_key"] == "0" * 49 for trace in traced["blocks"])
    np.testing.assert_array_equal(traced["selected_pcm"], clear["selected_pcm"])
    for trace in traced["blocks"]:
        formats = trace["formats"]
        assert "".join(str(int(a) ^ int(b)) for a, b in zip(formats["T49_before_key"], formats["PN49_in_T49_order"])) == formats["T49_after_key"]
    wrong = analyse_recording([encrypted], 0, 16386)
    assert any(trace["formats"]["INFO49_after_key"] != "0" * 49 for trace in wrong["blocks"])
    assert [t["hex"]["DIBIT36_received"] for t in wrong["blocks"]] == [t["hex"]["DIBIT36_received"] for t in traced["blocks"]]
    assert [t["fec"]["e0"] for t in wrong["blocks"]] == [t["fec"]["e0"] for t in traced["blocks"]]


def test_tch2_only_keeps_phase_98_and_147_without_inventing_tch1_bits():
    encrypted = encrypted_burst(999)
    partial = burst((None, None, *encrypted.blocks[2:]), secret=True)
    result = analyse_recording([partial], 0, 999)
    assert all("formats" not in trace for trace in result["blocks"][:2])
    assert result["blocks"][2]["pn196_range"] == [98, 146]
    assert all(t["formats"]["INFO49_after_key"] == "0" * 49 for t in result["blocks"][2:])


def test_history_is_not_reset_when_selecting_a_later_frame():
    result = analyse_recording([burst(), burst()], 1)
    first = result["blocks"][0]
    assert first["state_before"]["frame_index"] == 4
    assert first["model"]["gamma"] == -3.875
    reference = Decoder()
    outputs = [reference.decode(raw_info(), "DIBIT36").pcm for _ in range(8)]
    np.testing.assert_array_equal(result["selected_pcm"], np.concatenate(outputs[4:]))


def test_field_help_uses_gain_history_and_does_not_promote_untrusted_candidates():
    trace = analyse_recording([burst(), burst()], 1)["blocks"][0]
    explanation = field_explanation(trace["fields"][2], trace)
    assert "Δγ(-2)" in explanation and "last_gamma(-3.75)" in explanation
    assert "= -3.875" in explanation
    words = bitio.encode_u((0, 0, 0, 0))
    words[0] ^= 7
    words[1] ^= 7
    raw = bitio.c_to_dibit36(words)
    invalid = analyse_recording([burst((raw,) * 4)], 0)["blocks"][0]
    assert invalid["fec"]["failure"] is False
    assert invalid["fec"]["e0"] == invalid["fec"]["e1"] == 3
    assert invalid["meta"]["wire_type"] == "UNTRUSTED_FEC"
    assert "通常音声モデルには採用されていません" in field_explanation(invalid["fields"][0], invalid)
    assert "今回の復元" not in field_explanation(invalid["fields"][0], invalid)
    state = state_explanation(invalid)
    assert "T=e0+e1=6" in state and "failure=False" in state
    assert "前の合成モデルの反復" in state


def test_missing_bursts_are_explicit_codec_events_before_the_selected_frame():
    result = analyse_recording([burst(), burst(missed=2)], 1)
    assert result["blocks"][0]["state_before"]["frame_index"] == 12
    assert result["blocks"][0]["state_before"]["sample_position"] == 1920


def test_known_data_slots_are_not_decoded_as_ambe():
    data = VoiceBurst((raw_info(),) * 4, 1, 4, True)
    result = analyse_recording([data], 0)
    assert all(trace["meta"]["action"] == "NOT_VOICE" for trace in result["blocks"])
    assert all("formats" not in trace for trace in result["blocks"])
    assert not np.any(result["selected_pcm"])
    mixed = VoiceBurst((raw_info(),) * 4, 1, 2, True)
    result = analyse_recording([mixed], 0)
    assert all("model" in trace for trace in result["blocks"][:2])
    assert all("unavailable" in trace for trace in result["blocks"][2:])


def test_codeword_error_masks_match_the_actual_received_bit_changes():
    words = bitio.encode_u((0, 0, 0, 0))
    words[0] ^= 1 << 17
    words[1] ^= 1 << 13
    raw = bitio.c_to_dibit36(words)
    trace = analyse_recording([burst((raw,) * 4)], 0)["blocks"][0]
    assert trace["fec"]["e0"] == trace["fec"]["e1"] == 1
    assert trace["fec"]["changed_code72"] == [6, 33]
    assert len(trace["fec"]["changed_wire"]) == 2
    assert trace["formats"]["INFO49_after_key"] == "0" * 49


def test_fec_erasure_does_not_report_a_synthesized_pitch_model():
    code = bytes.fromhex("00000742cc46000000")  # supplied ZERO_T5 fixture: e0=3,e1=2
    code = bytearray(code)
    code[2] ^= 8  # four C0 bit errors instead of three
    raw = bitio.c_to_dibit36(bitio.code72_to_c(bytes(code)))
    trace = analyse_recording([burst((raw,) * 4)], 0)["blocks"][0]
    assert trace["fec"]["failure"] is True
    assert trace["meta"]["wire_type"] == "UNTRUSTED_FEC"
    assert trace["meta"]["action"] == "REPEAT"
    assert "model" not in trace


def test_saved_soft_codeword_is_validated_and_invalid_one_falls_back():
    words = bitio.encode_u((0, 0, 0, 0))
    words[0] ^= 1 << 17
    raw = bitio.c_to_dibit36(words)
    result = analyse_recording([burst((raw,) * 4, soft_blocks=(raw_info(),) * 4)], 0, use_soft=True)
    assert result["blocks"][0]["fec"]["procedure"] == "FEC-SOFT-ML-CODEWORD-v1"
    invalid = analyse_recording([burst(soft_blocks=(b"x",) * 4)], 0, use_soft=True)
    assert "硬判定へ戻しました" in invalid["blocks"][0]["soft_note"]


def test_tone_uses_tone_layout_and_never_pitch_fields():
    tone_id, ad = 128, 20
    u = [(63 << 6) | (ad >> 1), (tone_id << 4) | (tone_id >> 4),
         ((tone_id & 15) << 7) | (tone_id >> 1), ((tone_id & 1) << 13) | (tone_id << 5) | ((ad & 1) << 4)]
    raw = raw_info(bitio.u_to_info49(u))
    trace = analyse_recording([burst((raw,) * 4)], 0)["blocks"][0]
    assert trace["fields"] == [] and "model" not in trace
    assert trace["meta"]["action"] == "TONE"
    assert trace["tone"]["ids"] == (128,) * 4
    assert len(trace["tone"]["frequency_hz"]) == 2


@pytest.mark.parametrize("key", ["", "x", "1.5", -1, 32768, "１２３", True])
def test_invalid_trial_keys_are_rejected(key):
    with pytest.raises(ValueError):
        parse_trial_key(key)


def test_cancellation_stops_history_restoration():
    with pytest.raises(AnalysisCancelled):
        analyse_recording([burst()], 0, cancelled=lambda: True)


def test_received_capture_matches_the_existing_codec_with_real_spectral_fields():
    from core.audio.independent_ambe import IndependentAmbe
    path = Path(__file__).resolve().parents[2] / "data/codec_test/20261006_115636_3R-CH30/ambe3600x2450_72bit.bin"
    if not path.exists():
        pytest.skip("Reference capture not installed")
    raw = path.read_bytes()[:36 * 8]
    blocks = tuple(raw[i:i + 9] for i in range(0, len(raw), 9))
    bursts = [burst(blocks[i:i + 4]) for i in range(0, len(blocks), 4)]
    result = analyse_recording(bursts, 5)
    codec = IndependentAmbe()
    direct = np.concatenate([codec.decode_raw(block)[0] for block in blocks])
    np.testing.assert_array_equal(result["selected_pcm"], direct[5 * 640:6 * 640])
    assert any(trace["fields"][3]["value"] != 0 for trace in result["blocks"] if trace["fields"])
    for trace in result["blocks"]:
        if trace.get("model"):
            assert len(trace["model"]["M"]) == len(trace["model"]["E"]) == trace["model"]["L"]
            assert np.all(np.isfinite(trace["model"]["Lambda"]))
