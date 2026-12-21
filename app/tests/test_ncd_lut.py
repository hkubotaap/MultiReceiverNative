# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Frozen LUT provenance, comparison transport and real CPU inference integration."""
import hashlib
import io
import json
import os
import subprocess
import sys
import wave

import numpy as np
import pytest

from core.analysis import codec_comparison as cc, ncd_lut as lut, ncd_lut_v3 as lut_v3
from core.analysis.ambe_voice import VoiceBurst
from test_ambe_voice_analysis import burst
from test_neural_vocoder import FAKE_WORKER


def frozen_tables(tmp_path, monkeypatch):
    research = tmp_path / "research/table_free_decoder"
    research.mkdir(parents=True)
    for name in lut.SOURCES:
        (research / name).parent.mkdir(parents=True, exist_ok=True)
        (research / name).write_text("# test source\n", encoding="utf-8")
    for name in lut.RUNTIME_SOURCES:
        (tmp_path / lut.RUNTIME_DIR).mkdir(parents=True, exist_ok=True)
        (tmp_path / lut.RUNTIME_DIR / name).write_text("# test runtime\n", encoding="utf-8")
    library = tmp_path / lut.NATIVE_LIBRARY
    library.parent.mkdir(parents=True, exist_ok=True)
    library.write_bytes(b"test native DSP library")
    monkeypatch.setattr(lut, "NATIVE_LIBRARY_SHA256", hashlib.sha256(library.read_bytes()).hexdigest())
    tables = tmp_path / "tables.npz"
    tables.write_bytes(b"learned harmonic tables")
    path = tmp_path / "frozen_selection.json"
    path.write_text(json.dumps({"alignment_samples": 160, "selection_language": "ja_jp",
        "selected": {"label": "scale1024_context50_cold0", "checkpoint": tables.name,
                     "checkpoint_sha256": hashlib.sha256(tables.read_bytes()).hexdigest(),
                     "global_scale": 1024, "context_strength": .5, "cold_start": False,
                     "gain": .9901146645568143, "gain_db": -.08629014237961175}}), encoding="utf-8")
    (tmp_path / "protocol.json").write_text(json.dumps({"receiver_neural_inference": False,
        "receiver_gpu": False, "future_frames": 0}), encoding="utf-8")
    return path, tables


def test_status_verifies_tables_without_starting_inference(tmp_path, monkeypatch):
    selection, tables = frozen_tables(tmp_path, monkeypatch)
    monkeypatch.setenv("AMBE_AI_ROOT", str(tmp_path))
    monkeypatch.setenv("AMBE_AI_NCD_LUT_SELECTION", str(selection))
    monkeypatch.setattr(lut, "Worker", lambda: pytest.fail("availability started inference"))
    problem, provenance = lut.status()
    assert problem is None
    assert provenance["profile"] == "NCD-LUT-v2"
    assert provenance["backend"] == "NativeARCodebookDecoder"
    assert provenance["native_library_sha256"] == lut.NATIVE_LIBRARY_SHA256
    assert provenance["receiver_neural_inference"] is False
    assert provenance["future_frames"] == 0 and provenance["alignment_samples"] == 160
    assert provenance["selection_language"] == "ja_jp"
    assert provenance["settings_baked_into_tables"] == {"global_scale": 1024, "context_strength": .5,
        "cold_start": False, "gain": .9901146645568143, "gain_db": -.08629014237961175}
    assert provenance["protocol_sha256"] == hashlib.sha256((tmp_path / "protocol.json").read_bytes()).hexdigest()
    assert set(provenance["source_sha256"]) == set(lut.SOURCES)
    row = next(row for row in cc.codec_status() if row["id"] == "ncd-lut")
    assert row["available"] and not row["default_selected"]  # superseded by v3
    assert "C/CPU" in row["label"]
    tables.write_bytes(b"changed")
    problem, _ = lut.status()
    assert "ハッシュ" in problem
    assert not next(row for row in cc.codec_status() if row["id"] == "ncd-lut")["available"]


def test_custom_inline_constraints_remain_supported(tmp_path, monkeypatch):
    selection, tables = frozen_tables(tmp_path, monkeypatch)
    value = json.loads(selection.read_text())
    value["receiver_neural_inference"] = False
    selection.write_text(json.dumps(value))
    (tmp_path / "protocol.json").unlink()
    assert lut.read_selection(tmp_path, selection)[2] == tables


@pytest.mark.parametrize("absolute", [False, True])
def test_native_library_override(tmp_path, monkeypatch, absolute):
    library = tmp_path / "custom.dll"
    library.write_bytes(b"custom native build")
    monkeypatch.setenv("NCD_LUT_NATIVE_LIBRARY", str(library) if absolute else library.name)
    assert lut.read_native_library(tmp_path) == library


@pytest.mark.parametrize("change", ["neural", "protocol_neural", "protocol_gpu", "protocol_future",
    "no_protocol", "no_hash", "no_tables", "no_source", "no_native", "wrong_native_hash", "malformed"])
def test_incomplete_or_wrong_selections_are_unavailable(tmp_path, monkeypatch, change):
    selection, tables = frozen_tables(tmp_path, monkeypatch)
    value = json.loads(selection.read_text())
    if change == "neural":
        value["receiver_neural_inference"] = True
    elif change.startswith("protocol_"):
        protocol = tmp_path / "protocol.json"
        constraints = json.loads(protocol.read_text())
        constraints[{"protocol_neural": "receiver_neural_inference", "protocol_gpu": "receiver_gpu",
                     "protocol_future": "future_frames"}[change]] = 1 if change == "protocol_future" else True
        protocol.write_text(json.dumps(constraints))
    elif change == "no_protocol":
        (tmp_path / "protocol.json").unlink()
    elif change == "no_hash":
        del value["selected"]["checkpoint_sha256"]
    elif change == "no_tables":
        tables.unlink()
    elif change == "no_source":
        (tmp_path / "research/table_free_decoder" / lut.SOURCES[0]).unlink()
    elif change == "no_native":
        (tmp_path / lut.NATIVE_LIBRARY).unlink()
    elif change == "wrong_native_hash":
        (tmp_path / lut.NATIVE_LIBRARY).write_bytes(b"changed native library")
    else:
        value = []
    selection.write_text(json.dumps(value))
    monkeypatch.setenv("AMBE_AI_ROOT", str(tmp_path))
    monkeypatch.setenv("AMBE_AI_NCD_LUT_SELECTION", str(selection))
    assert lut.status()[0] is not None


def test_missing_project_is_unavailable_and_python_override_is_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("AMBE_AI_ROOT", str(tmp_path / "missing"))
    monkeypatch.setenv("DCR_NCD_PYTHON", "stream-python")
    monkeypatch.setenv("DCR_NCD_LUT_PYTHON", "lut-python")
    assert lut.python_command() == ["lut-python"]
    assert lut.status()[0] is not None


def test_comparison_resets_at_control_and_exports_pcm_and_runtime(tmp_path, monkeypatch):
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    worker = lut.Worker(command=[sys.executable], root=tmp_path, script=script)
    worker.info.update(device="CPU", device_type="cpu", backend="NativeARCodebookDecoder",
                       receiver_neural_inference=False)
    monkeypatch.setattr(lut, "shared_worker", lambda: worker)
    monkeypatch.setattr(lut, "status", lambda: (None, {"profile": "NCD-LUT-v2", "tables_sha256": "test"}))
    try:
        control = VoiceBurst((None,) * 4, 0, 0, True)
        result = cc.compare([burst(), control, burst()], ["independent-python", "ncd-lut"], repeats=2)
        reference, row = result["codecs"]
        assert "error" not in row, row.get("error")
        assert row["pcm"].shape == reference["pcm"].shape == (1280,)
        np.testing.assert_array_equal(row["pcm"][:640], row["pcm"][640:])
        assert row["actions"] == {"VOICE": 8} and len(row["timings_seconds"]) == 2
        assert row["provenance"]["runtime"]["receiver_neural_inference"] is False
        path = cc.export_comparison(result, tmp_path / "export")
        report = json.loads(path.read_text(encoding="utf-8"))
        assert report["codecs"][1]["provenance"] == row["provenance"]
        with wave.open(str(path.parent / "ncd-lut.wav"), "rb") as wav:
            assert (wav.getframerate(), wav.getnchannels(), wav.getnframes()) == (8000, 1, 1280)
            np.testing.assert_array_equal(np.frombuffer(wav.readframes(1280), "<i2"), row["pcm"])
    finally:
        worker.close()
    assert worker.process.returncode == 0


def test_lut_start_failure_keeps_other_codec_results(monkeypatch):
    def fail():
        raise lut.transport.WorkerError("LUT startup failed")
    monkeypatch.setattr(lut, "shared_worker", fail)
    result = cc.compare([burst()], ["ncd-lut", "independent-python"])
    assert "LUT startup failed" in result["codecs"][0]["error"]
    assert result["codecs"][1]["pcm"].shape == (640,)


@pytest.fixture(params=[lut, lut_v3], ids=["v2", "v3"])
def real_worker(request):
    if os.environ.get("DCR_NCD_LUT_TEST") != "1":
        pytest.skip("set DCR_NCD_LUT_TEST=1 to load local ambe_ai learned tables")
    module = request.param
    assert module.status()[0] is None, module.status()[0]
    worker = module.Worker()
    worker.module = module
    yield worker
    worker.close()
    assert worker.process.returncode == 0


def speech_bits():
    bits = np.random.default_rng(94).integers(0, 2, (32, 49), dtype=np.uint8)
    bits[:, :4] = 0
    return bits


def test_real_lut_matches_direct_source_without_applying_gain_twice(real_worker):
    script = """import io
import sys
import numpy as np
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[4])
from ar_codebook_runtime import ARCodebookDecoder
from native_codebook_runtime import NativeARCodebookDecoder
bits = np.load(io.BytesIO(sys.stdin.buffer.read()), allow_pickle=False)
output = io.BytesIO()
np.savez(output, native=NativeARCodebookDecoder(sys.argv[2], sys.argv[3]).render_fresh(bits).astype('<f4'),
    reference=ARCodebookDecoder(sys.argv[2]).render_fresh(bits).astype('<f4'))
sys.stdout.buffer.write(output.getvalue())
"""
    bits = speech_bits()
    zero = np.zeros(49, np.uint8)
    zero[:6], zero[12:44] = 1, 1
    # Exercise both a fresh stream and the learned startup after known silence.
    bits = np.concatenate([bits[:16], zero[None], bits[16:]])
    source = io.BytesIO()
    np.save(source, bits, allow_pickle=False)
    module = real_worker.module
    _, _, tables = lut.read_selection(lut.project_root(), lut.selection_path())
    result = subprocess.run([*lut.python_command(), "-B", "-c", script,
        str(lut.project_root() / lut.RESEARCH_DIR), str(tables), str(module.native_library_path()),
        real_worker.info["runtime"]],
        input=source.getvalue(), capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    with np.load(io.BytesIO(result.stdout), allow_pickle=False) as output:
        expected, reference = output["native"], output["reference"]
    decoded = real_worker.decode_many(bits)
    assert [kind for _, kind in decoded] == [0] * 16 + [1] + [0] * 16
    actual = np.concatenate([pcm for pcm, _ in decoded])
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_allclose(actual, reference, rtol=2e-5, atol=1e-6)
    delta = lut.to_pcm16(actual).astype(np.int32) - lut.to_pcm16(reference).astype(np.int32)
    assert np.max(np.abs(delta)) <= 1
    assert np.isfinite(actual).all() and actual.any()
    assert real_worker.info["backend"] == "NativeARCodebookDecoder"
    assert real_worker.info["native_library_sha256"] == module.NATIVE_LIBRARY_SHA256
    assert real_worker.info["profile"] == module.status()[1]["profile"]
    assert real_worker.info["abi"] == (2 if module is lut_v3 else 1)
    assert real_worker.info["device_type"] == "cpu"
    assert real_worker.info["receiver_neural_inference"] is False


def test_real_lut_reset_batch_and_causality(real_worker):
    bits = speech_bits()
    single = np.concatenate([real_worker.decode(frame)[0] for frame in bits])
    real_worker.reset()
    batched = np.concatenate([pcm for pcm, _ in real_worker.decode_many(bits)])
    np.testing.assert_array_equal(single, batched)
    changed = bits.copy()
    changed[16:, 10:20] ^= 1
    real_worker.reset()
    altered = np.concatenate([pcm for pcm, _ in real_worker.decode_many(changed)])
    np.testing.assert_array_equal(single[:16 * 160], altered[:16 * 160])


def test_real_lut_unsupported_frames_do_not_advance_state_and_zero_is_silent(real_worker):
    bits = speech_bits()
    unsupported = np.ones(49, np.uint8)
    interrupted = real_worker.decode_many([bits[0], unsupported, bits[1]])
    assert interrupted[1][1] == 2 and not interrupted[1][0].any()
    with pytest.raises(ValueError):
        real_worker.decode(bytes([2] * 49))
    real_worker.reset()
    clean = real_worker.decode_many(bits[:2])
    np.testing.assert_array_equal(interrupted[0][0], clean[0][0])
    np.testing.assert_array_equal(interrupted[2][0], clean[1][0])
    zero = np.zeros(49, np.uint8)
    zero[:6], zero[12:44] = 1, 1
    pcm, kind = real_worker.decode(zero)
    assert kind == 1 and not pcm.any()


def test_v3_profile_uses_its_own_dll_and_live_runtime(tmp_path, monkeypatch):
    selection, _ = frozen_tables(tmp_path, monkeypatch)
    library = tmp_path / lut_v3.NATIVE_LIBRARY
    library.parent.mkdir(parents=True, exist_ok=True)
    library.write_bytes(b"v3 native library")
    monkeypatch.setattr(lut_v3, "NATIVE_LIBRARY_SHA256", hashlib.sha256(library.read_bytes()).hexdigest())
    for name in lut.RUNTIME_SOURCES:
        (tmp_path / lut.RESEARCH_DIR / name).write_text("# live runtime\n", encoding="utf-8")
    monkeypatch.setenv("AMBE_AI_ROOT", str(tmp_path))
    monkeypatch.setenv("AMBE_AI_NCD_LUT_SELECTION", str(selection))
    monkeypatch.setenv("NCD_LUT_NATIVE_LIBRARY", "v2-only.dll")  # v2 override never reaches v3
    problem, provenance = lut_v3.status()
    assert problem is None, problem
    assert provenance["profile"] == "NCD-LUT-v3"
    assert provenance["native_library"] == str(library)
    assert provenance["runtime"] == str(tmp_path / lut.RESEARCH_DIR)
    row = next(row for row in cc.codec_status() if row["id"] == "ncd-lut-v3")
    assert row["available"] and row["default_selected"]
    assert "声織" in row["label"] and "Koeori" in row["label"] and "v3" in row["label"]
    library.write_bytes(b"changed")
    assert "ハッシュ" in lut_v3.status()[0]
