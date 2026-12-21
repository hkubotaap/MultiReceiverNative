# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""No interpreter helper: live availability, pinned hashes and generated metadata."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import pytest

APP = Path(__file__).resolve().parents[1]
EXE = APP.parent / "native_ui/build/controller_vocoders.exe"
pytestmark = pytest.mark.skipif(not EXE.is_file(), reason="controller_vocoders not built")


def run(app=APP, **env):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(app=str(app))).encode(), capture_output=True,
                            env={**os.environ, **env}, timeout=30)
    reply = json.loads(result.stdout)
    assert reply["error"] is None, reply
    return reply["catalog"]


def row(catalog, name, kind="ambe"):
    return next(r for r in catalog[kind] if r["id"] == name)


def generator():
    spec = importlib.util.spec_from_file_location("vocoder_export", APP / "tools/export_vocoder_catalog.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def test_catalog_metadata_is_current():
    assert generator().render() == (APP.parent / "native_ui/controller/vocoder_data.inc").read_text(encoding="utf8")


def test_recording_catalog_allows_batch_engines_without_enabling_live():
    request=dict(app=str(APP),recording=True)
    result=subprocess.run([str(EXE)],input=json.dumps(request).encode(),capture_output=True,timeout=30)
    recording=json.loads(result.stdout)['catalog']
    live=run()
    for name in ('neural-gpu-v2','ambe2-neurodec'):
        assert not row(live,name)['available']
        assert row(recording,name)['available'],row(recording,name)


@pytest.mark.parametrize('recording',[False,True])
def test_default_ambe_distribution_does_not_offer_missing_engines(tmp_path,recording):
    app=tmp_path/'app';app.mkdir()
    (app/'runtime_features.json').write_text(json.dumps(dict(default_ambe_only=True)),encoding='utf-8')
    result=subprocess.run([str(EXE)],input=json.dumps(dict(app=str(app),recording=recording)).encode(),capture_output=True,timeout=10)
    catalog=json.loads(result.stdout)['catalog']
    assert [r['id'] for r in catalog['ambe']]==['auto']
    assert catalog['ambe'][0]['available']
    assert not any(r['available'] for r in catalog['ralcwi'])


def test_real_bundled_availability_matches_reference():
    from core.audio.vocoders import catalog
    expected, actual = catalog(), run()
    for kind in expected:
        assert len(expected[kind]) == len(actual[kind])
        for a, b in zip(expected[kind], actual[kind]):
            for key in ("id", "label", "note", "available"):
                assert a[key] == b[key], (kind, a, b)
            assert bool(a["error"]) == bool(b["error"]), (a, b)


def test_no_python_is_required_to_list_engines(tmp_path):
    app = tmp_path / "app"; app.mkdir()
    result = run(app, PATH="", DCR_NEURAL_PYTHON="", AMBE_AI_ROOT=str(tmp_path / "missing"), RALCWI_AI_ROOT=str(tmp_path / "missing"))
    assert row(result, "auto")["available"]
    assert not row(result, "independent-c")["available"]
    assert row(result, "independent-c")["error"]


def test_ralcwi_disable_overrides_existing_models():
    result = run(DCR_RALCWI_AI="0")
    assert all(not r["available"] for r in result["ralcwi"] if r["id"].startswith("neural_"))
    assert row(result, "codebook_slots", "ralcwi")["available"]


def neural_selection(root):
    selection = dict(architecture="tuned")
    for name in ("base", "envelope", "voice"):
        (root / f"{name}.pt").write_bytes(name.encode())
        selection[name] = f"{name}.pt"
        selection[f"{name}_sha256"] = hashlib.sha256(name.encode()).hexdigest()
    (root / "selection.json").write_text(json.dumps(selection))
    return dict(AMBE_AI_ROOT=str(root), AMBE_AI_SELECTION="selection.json", DCR_NEURAL_PYTHON="explicit-runtime")


def test_changed_model_hash_is_rejected_and_refresh_recovers(tmp_path):
    env = neural_selection(tmp_path)
    assert row(run(**env), "neural-gpu")["available"]
    (tmp_path / "voice.pt").write_bytes(b"corrupt")
    result = row(run(**env), "neural-gpu")
    assert not result["available"] and "voice.pt" in result["error"]
    (tmp_path / "voice.pt").write_bytes(b"voice")
    assert row(run(**env), "neural-gpu")["available"]


def test_invalid_neural_architecture_and_missing_model(tmp_path):
    env = neural_selection(tmp_path)
    (tmp_path / "base.pt").unlink()
    assert not row(run(**env), "neural-gpu")["available"]
    (tmp_path / "selection.json").write_text('{"architecture":"wrong"}')
    assert not row(run(**env), "neural-gpu")["available"]


def test_offline_only_engines_keep_the_explanation():
    result = run()
    for name in ("neural-gpu-v2", "ambe2-neurodec"):
        r = row(result, name)
        assert not r["available"] and "区間一括復号専用" in r["error"]


def test_invalid_dll_is_unavailable(tmp_path):
    app = tmp_path / "app"; folder = app / "vendor/codec_compare"; folder.mkdir(parents=True)
    (folder / "mbelib.dll").write_bytes(b"not a DLL")
    assert not row(run(app), "mbelib")["available"]


def test_stream_metadata_and_device_policy_are_validated(tmp_path):
    config = generator().table()
    for name in ("base", "voice", "envelope"):
        (tmp_path / name).write_bytes(name.encode())
    selected = dict(kind="info49_receiver_codebooks_v1", checkpoint="envelope",
                    checkpoint_sha256=hashlib.sha256(b"envelope").hexdigest(), label="test", voicing_scale=2)
    (tmp_path / "stream.json").write_text(json.dumps(dict(selected=selected)))
    (tmp_path / "protocol.json").write_text(json.dumps(dict(baseline=dict(base="base", voice="voice"))))
    for name in config["stream_sources"]:
        path = tmp_path / "research/table_free_decoder" / name
        path.parent.mkdir(parents=True, exist_ok=True); path.touch()
    env = dict(AMBE_AI_ROOT=str(tmp_path), AMBE_AI_NCD_SELECTION="stream.json", DCR_NCD_DEVICE="cpu")
    assert row(run(**env), "ncd-stream")["available"]
    assert not row(run(**{**env, "DCR_NCD_DEVICE": "wrong"}), "ncd-stream")["available"]
    del selected["label"]
    (tmp_path / "stream.json").write_text(json.dumps(dict(selected=selected)))
    assert not row(run(**env), "ncd-stream")["available"]


def test_lut_constraints_and_pinned_table_hash(tmp_path):
    config = generator().table()
    (tmp_path / "tables").write_bytes(b"tables")
    (tmp_path / "custom.dll").touch()  # explicit DLL override: reference checks existence only
    selected = dict(checkpoint="tables", checkpoint_sha256=hashlib.sha256(b"tables").hexdigest())
    (tmp_path / "lut.json").write_text(json.dumps(dict(selected=selected)))
    protocol = dict(receiver_gpu=False, receiver_neural_inference=False, future_frames=0)
    (tmp_path / "protocol.json").write_text(json.dumps(protocol))
    for folder, names in [(config["lut_research"], config["lut_sources"]), (config["lut_runtime"], config["lut_runtime_sources"])]:
        for name in names:
            path = tmp_path / folder / name
            path.parent.mkdir(parents=True, exist_ok=True); path.touch()
    env = dict(AMBE_AI_ROOT=str(tmp_path), AMBE_AI_NCD_LUT_SELECTION="lut.json", NCD_LUT_NATIVE_LIBRARY="custom.dll")
    assert row(run(**env), "ncd-lut")["available"]
    (tmp_path / "tables").write_bytes(b"corrupt")
    assert not row(run(**env), "ncd-lut")["available"]
    (tmp_path / "tables").write_bytes(b"tables")
    protocol["future_frames"] = 1
    (tmp_path / "protocol.json").write_text(json.dumps(protocol))
    assert not row(run(**env), "ncd-lut")["available"]
