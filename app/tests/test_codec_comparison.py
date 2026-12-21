# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Common bit input, independent-codec retention and portable native evaluation."""
from dataclasses import replace
import json
import os
import struct
import wave

import numpy as np
import pytest

from core.analysis import codec_comparison as cc
from core.analysis.ambe_voice import AnalysisCancelled, VoiceBurst
from test_ambe_voice_analysis import burst, encrypted_burst, raw_info
from vendor.ambe2 import bitio


def test_secret_key_uses_all_four_original_pn_offsets():
    prepared, summary = cc.prepare([encrypted_burst(123)], key=123)
    assert [frame.block for frame in prepared] == [0, 1, 2, 3]
    assert all(frame.info == bytes(7) and frame.bits == bytes(49) for frame in prepared)
    assert [frame.reset for frame in prepared] == [True, False, False, False]
    assert summary["key"] == 123
    wrong, _ = cc.prepare([encrypted_burst(123)], key=42)
    assert any(frame.info != bytes(7) for frame in wrong)


def test_only_assigned_received_voice_is_used_and_control_resets_history():
    control = VoiceBurst((None,) * 4, 0, 0, True)
    unknown = replace(burst(), parity_ok=False)
    tch2 = replace(burst(), mode=1, missed=2)
    prepared, summary = cc.prepare([burst(), control, unknown, tch2])
    assert [(f.burst, f.block, f.reset) for f in prepared] == [
        (0, 0, True), (0, 1, False), (0, 2, False), (0, 3, False), (3, 2, True), (3, 3, False)]
    assert summary["counts"]["omitted_missing_20ms"] == 8
    assert summary["counts"]["omitted_nonvoice_or_unknown_20ms"] == 10
    assert summary["duration_seconds"] == pytest.approx(.12)


def test_soft_fec_validation_and_fallback_have_auditable_counts():
    words = bitio.encode_u((0, 0, 0, 0))
    words[0] ^= 1 << 17
    damaged = bitio.c_to_dibit36(words)
    prepared, summary = cc.prepare([burst((damaged,) * 4, soft_blocks=(raw_info(),) * 4)], use_soft=True)
    assert summary["counts"]["soft_used_20ms"] == 4
    assert all((f.e0, f.e1) == (1, 0) for f in prepared)
    _, fallback = cc.prepare([burst(soft_blocks=(b"x",) * 4), burst()], use_soft=True)
    assert fallback["counts"]["soft_rejected_20ms"] == 4
    assert fallback["counts"]["soft_unavailable_20ms"] == 4


def test_both_independent_backends_are_preserved_and_pcm_identical():
    result = cc.compare([burst(), burst()], ["independent-c", "independent-python"], repeats=2)
    fast, reference = result["codecs"]
    assert "error" not in fast and "error" not in reference
    np.testing.assert_array_equal(fast["pcm"], reference["pcm"])
    assert fast["actions"] == reference["actions"] == {"VOICE": 8}
    assert fast["pcm_sha256"] == reference["pcm_sha256"]
    assert len(fast["timings_seconds"]) == 2
    assert fast["rtf"] == pytest.approx(fast["seconds"] / .16)


@pytest.mark.skipif(os.name != "nt", reason="Bundled native comparison DLLs are Windows x64")
def test_bundled_native_codecs_load_without_developer_path_and_repeat():
    status = {s["id"]: s for s in cc.codec_status()}
    # mbelib-neo is left out of the distribution (ETSI TETRA tables), so it is
    # checked only where its DLL has been built locally.
    names = ["mbelib", "opendmr"]
    if (cc.NATIVE / "mbelib-neo.dll").is_file():
        names.insert(1, "mbelib-neo")
    assert all(status[name]["available"] for name in names), status
    assert all(len(status[name]["provenance"]["commit"]) == 40 for name in names)
    first = cc.compare([burst(), burst()], names)
    second = cc.compare([burst(), burst()], names)
    for a, b in zip(first["codecs"], second["codecs"]):
        assert "error" not in a and "error" not in b
        assert a["pcm"].shape == (1280,) and a["pcm"].dtype == np.int16
        assert a["pcm_sha256"] == b["pcm_sha256"]


def test_one_failed_codec_keeps_the_other_results(monkeypatch):
    actual = cc._decoder
    def factory(name):
        if name == "mbelib":
            raise OSError("missing optional DLL")
        return actual(name)
    monkeypatch.setattr(cc, "_decoder", factory)
    result = cc.compare([burst()], ["mbelib", "independent-c"])
    assert "missing optional DLL" in result["codecs"][0]["error"]
    assert result["codecs"][1]["pcm"].shape == (640,)
    with pytest.raises(AnalysisCancelled):
        cc.compare([burst()], ["independent-c"], cancelled=lambda: True)


def test_export_contains_exact_pcm_inputs_fec_and_provenance(tmp_path):
    result = cc.compare([burst()], ["independent-c"])
    path = cc.export_comparison(result, tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    assert "pcm" not in report["codecs"][0]
    assert report["inputs"][0]["info49"] == "00" * 7
    assert report["summary"]["input_sha256"] == result["summary"]["input_sha256"]
    with wave.open(str(tmp_path / "independent-c.wav"), "rb") as stream:
        assert (stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) == (8000, 1, 2)
        np.testing.assert_array_equal(np.frombuffer(stream.readframes(640), "<i2"), result["codecs"][0]["pcm"])
    assert cc.signal_metrics(np.zeros(160, np.int16))["dbfs"] is None
    assert cc.signal_metrics(np.array([-32768, 32767, 0], np.int16))["clipped_samples"] == 2


def test_raw_loader_does_not_use_misaligned_metadata(tmp_path):
    raw = tmp_path / "test.t98raw"
    raw.write_bytes(struct.pack("<8sqqII", b"T98RAW03", 351275000, 0, 4, 9) + bytes(20) + raw_info() * 8)
    edu = tmp_path / "test.jsonl"
    edu.write_text(json.dumps({"type": "frame", "F": 1, "rich": {"M": 0, "parityOK": False}}), encoding="utf-8")
    bursts, source = cc.load_recording(raw, edu)
    assert len(bursts) == 2 and source["metadata_aligned"] is False
    assert all(b.mode == 3 and b.parity_ok and not b.soft_blocks for b in bursts)


@pytest.mark.parametrize("kwargs", [{"key": 32768}, {"repeats": 0}, {"repeats": True}])
def test_bad_settings_are_rejected(kwargs):
    with pytest.raises(ValueError):
        cc.compare([burst()], ["independent-c"], **kwargs)


def test_ambe2c_matches_the_bundled_reference_decoder():
    import importlib.util
    from core.analysis import codec_comparison as cc
    from pathlib import Path
    import numpy as np
    # blip25.py alone, not the ambe2_neurodec package: its __init__ imports torch, whose
    # bundled OpenMP runtime (torch/lib/libiomp5md.dll) clashes with numpy's MKL copy
    # (Library/bin): the next BLAS/LAPACK call in this process aborts ("OMP: Error #15").
    spec = importlib.util.spec_from_file_location(
        "blip25", Path(cc.NATIVE) / "sources/ambe2-neurodec/ambe2_neurodec/blip25.py")
    blip25 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(blip25)
    bits = np.random.default_rng(5).integers(0, 2, (40, 49), dtype=np.uint8)
    decoder = cc._decoder("ambe2-c")
    try:
        frame = lambda b: cc.InputFrame(0, 0, b"\0" * 7, bytes(b), 0, 0, False, False)
        pcm = np.concatenate([decoder.decode(frame(b))[0] for b in bits])
    finally:
        decoder.close()
    assert np.array_equal(pcm, blip25.decode(bits))
