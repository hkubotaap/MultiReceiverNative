# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Frozen NCD selection, isolated-worker transport and common comparison inputs."""
import hashlib
import json
import os
import sys

import numpy as np
import pytest

from core.analysis import codec_comparison as cc, ncd_stream as ncd
from test_ambe_voice_analysis import burst
from test_neural_vocoder import FAKE_WORKER


def fake_selection(tmp_path):
    experiment = tmp_path / 'experiment'
    experiment.mkdir()
    research = tmp_path / 'research/table_free_decoder'
    research.mkdir(parents=True)
    for name in ('compiled_receiver.py', 'compiled_synth.py', 'numpy_receiver.py'):
        (research / name).write_text('# test only')
    for name in ('base', 'codebook', 'voice'):
        (tmp_path / (name + '.pt')).write_bytes(name.encode())
    digest = lambda name: hashlib.sha256((tmp_path / (name + '.pt')).read_bytes()).hexdigest()
    (experiment / 'protocol.json').write_text(json.dumps({'baseline': {
        'base': 'base.pt', 'voice': 'voice.pt', 'voice_sha256': digest('voice')}}))
    path = experiment / 'frozen_selection.json'
    path.write_text(json.dumps({'selected': {'label': 'test-codebook', 'kind': 'info49_receiver_codebooks_v1',
        'checkpoint': 'codebook.pt', 'checkpoint_sha256': digest('codebook'), 'voicing_scale': 3.0}}))
    return path


def test_ncd_availability_uses_frozen_models_without_starting_a_worker(tmp_path, monkeypatch):
    selection = fake_selection(tmp_path)
    monkeypatch.setenv('AMBE_AI_ROOT', str(tmp_path))
    monkeypatch.setenv('AMBE_AI_NCD_SELECTION', str(selection))
    monkeypatch.setattr(ncd, 'Worker', lambda: pytest.fail('availability started a worker'))
    monkeypatch.setattr(ncd, '_cuda_available', lambda _: pytest.fail('availability probed CUDA'))
    problem, provenance = ncd.status()
    assert problem is None
    assert provenance['selected'] == 'test-codebook' and provenance['future_frames'] == 0
    assert set(provenance['models_sha256']) == {'base', 'envelope', 'voice'}
    row = next(row for row in cc.codec_status() if row['id'] == 'ncd-stream')
    assert row['available'] and row['default_selected']
    (tmp_path / 'codebook.pt').write_bytes(b'changed')
    assert 'ハッシュ' in ncd.status()[0]


def test_ncd_rejects_a_different_model_family_and_reports_missing_project(tmp_path, monkeypatch):
    selection = fake_selection(tmp_path)
    data = json.loads(selection.read_text())
    data['selected']['kind'] = 'info49_source_features_v1'
    selection.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='コードブック'):
        ncd.read_selection(tmp_path, selection)
    monkeypatch.setenv('AMBE_AI_ROOT', str(tmp_path / 'missing'))
    problem, _ = ncd.status()
    assert problem


def test_ncd_transport_can_compare_beside_the_existing_codecs(tmp_path, monkeypatch):
    script = tmp_path / 'fake.py'
    script.write_text(FAKE_WORKER)
    worker = ncd.Worker(command=[sys.executable], root=tmp_path, script=script, selection=tmp_path / 'selected.json')
    monkeypatch.setattr(ncd, 'shared_worker', lambda: worker)
    monkeypatch.setattr(ncd, 'status', lambda: (None, {'profile': 'fake-ncd'}))
    try:
        result = cc.compare([burst(), burst()], ['independent-python', 'ncd-stream'], repeats=2)
        reference, row = result['codecs']
        assert 'error' not in row, row.get('error')
        assert row['provenance'] == {'profile': 'fake-ncd'}
        assert row['pcm'].shape == reference['pcm'].shape == (1280,)
        assert len(row['timings_seconds']) == 2
        worker.info.update(device_type='cuda', device='Fake GPU', backend='CudaGraphWaveformDecoder')
        result = cc.compare([burst()], ['ncd-stream'])
        row = result['codecs'][0]
        assert row['label'] == 'NCD-Stream (GPU)'
        assert row['provenance']['runtime']['device'] == 'Fake GPU'
        assert row['provenance']['backend'] == 'CudaGraphWaveformDecoder'
    finally:
        worker.close()
    assert worker.process.returncode == 0


def test_runtime_prefers_a_cuda_interpreter_and_falls_back_when_none_is_available(monkeypatch):
    monkeypatch.delenv('DCR_NCD_PYTHON', raising=False)
    monkeypatch.setattr(ncd, 'python_candidates', lambda: [['cpu-python'], ['gpu-python']])
    monkeypatch.setattr(ncd, 'python_command', lambda: ['cpu-python'])
    monkeypatch.setattr(ncd, '_cuda_available', lambda command: command == ('gpu-python',))
    assert ncd.choose_runtime('auto') == (['gpu-python'], 'cuda')
    assert ncd.choose_runtime('cpu') == (['cpu-python'], 'cpu')
    monkeypatch.setattr(ncd, '_cuda_available', lambda _: False)
    assert ncd.choose_runtime('auto') == (['cpu-python'], 'cpu')
    with pytest.raises(ncd.transport.WorkerError, match='CUDA'):
        ncd.choose_runtime('cuda')


def test_explicit_interpreter_is_honored_without_probing_others(monkeypatch):
    monkeypatch.setenv('DCR_NCD_PYTHON', 'chosen-python')
    monkeypatch.setattr(ncd, '_cuda_available', lambda _: pytest.fail('explicit interpreter was ignored'))
    assert ncd.choose_runtime('auto') == (['chosen-python'], 'auto')
    assert ncd.choose_runtime('cpu') == (['chosen-python'], 'cpu')
    with pytest.raises(ValueError):
        ncd.device_policy('invalid')


def test_cuda_probe_failure_is_treated_as_unavailable(monkeypatch):
    import subprocess
    ncd._cuda_available.cache_clear()
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired('probe', 20)
    monkeypatch.setattr(ncd.subprocess, 'run', timeout)
    assert not ncd._cuda_available(('missing-test-python',))
    ncd._cuda_available.cache_clear()


def test_failed_gpu_start_uses_a_fresh_cpu_worker(tmp_path, monkeypatch):
    script = tmp_path / 'startup_fallback.py'
    script.write_text("import sys\nif sys.argv[sys.argv.index('--device')+1] == 'cuda':\n"
                      "    print('{\"error\":\"CUDA startup failed\"}', flush=True)\n    sys.exit(1)\n" + FAKE_WORKER)
    monkeypatch.setattr(ncd, 'choose_runtime', lambda _: ([sys.executable], 'cuda'))
    monkeypatch.setattr(ncd, 'python_command', lambda: [sys.executable])
    worker = ncd.Worker(root=tmp_path, script=script, device='auto')
    try:
        assert 'CUDA startup failed' in worker.info['fallback_reason']
        worker.reset()
        assert worker.decode(bytes(49))[1] == 0
    finally:
        worker.close()
    assert worker.process.returncode == 0


def test_forced_cuda_failure_does_not_silently_change_device(monkeypatch):
    attempts = []
    def fail(self, **kwargs):
        attempts.append(kwargs['worker_args'])
        raise ncd.transport.WorkerError('CUDA failed')
    monkeypatch.setattr(ncd.transport.Worker, '__init__', fail)
    with pytest.raises(ncd.transport.WorkerError, match='CUDA failed'):
        ncd.Worker(command=[sys.executable], device='cuda')
    assert attempts == [('--device', 'cuda')]


@pytest.mark.skipif(os.environ.get('DCR_NCD_STREAM_TEST') != '1', reason='opt in to loading local ambe_ai models')
def test_real_ncd_is_causal_and_deterministic_in_streaming_and_batch_modes():
    bits = np.random.default_rng(92).integers(0, 2, (24, 49), dtype=np.uint8)
    bits[:, :4] = 0
    worker = ncd.Worker()
    try:
        worker.reset()
        single = np.concatenate([worker.decode(frame)[0] for frame in bits])
        worker.reset()
        batched = np.concatenate([pcm for pcm, status in worker.decode_many(bits) if status == 0])
        assert np.isfinite(single).all() and np.array_equal(single, batched)
        changed = bits.copy()
        changed[12:, 10:20] ^= 1
        worker.reset()
        altered = np.concatenate([pcm for pcm, _ in worker.decode_many(changed)])
        np.testing.assert_array_equal(single[:12 * 160], altered[:12 * 160])
        unsupported = np.ones(49, np.uint8)
        worker.reset()
        interrupted = worker.decode_many([bits[0], unsupported, bits[1]])
        assert interrupted[1][1] == 2 and not interrupted[1][0].any()
        worker.reset()
        clean = worker.decode_many(bits[:2])
        np.testing.assert_array_equal(interrupted[0][0], clean[0][0])
        np.testing.assert_array_equal(interrupted[2][0], clean[1][0])
        zero = np.zeros(49, np.uint8)
        zero[:6], zero[12:44] = 1, 1
        pcm, kind = worker.decode(zero)
        assert kind == 1 and not pcm.any()
    finally:
        worker.close()
    assert worker.process.returncode == 0


@pytest.mark.skipif(os.environ.get('DCR_NCD_GPU_TEST') != '1', reason='opt in to comparing actual CUDA and CPU models')
def test_real_cuda_and_cpu_use_the_same_model_and_numerically_agree():
    bits = np.random.default_rng(93).integers(0, 2, (64, 49), dtype=np.uint8)
    bits[:, :4] = 0
    cpu, gpu = ncd.Worker(device='cpu'), None
    try:
        gpu = ncd.Worker(device='cuda')
        assert cpu.info['device_type'] == 'cpu' and cpu.info['backend'] == 'CompiledReceiver'
        assert gpu.info['device_type'] == 'cuda' and gpu.info['backend'] == 'CudaGraphWaveformDecoder'
        assert cpu.info['selected'] == gpu.info['selected'] == 'codebook_voice'
        a = np.concatenate([pcm for pcm, _ in cpu.decode_many(bits)]).astype(np.float64)
        b = np.concatenate([pcm for pcm, _ in gpu.decode_many(bits)]).astype(np.float64)
        relative_rms = np.sqrt(np.mean((a-b)**2) / max(np.mean(a*a), 1e-20))
        assert np.isfinite(b).all() and relative_rms < .005, relative_rms
    finally:
        cpu.close()
        if gpu is not None:
            gpu.close()
    assert cpu.process.returncode == gpu.process.returncode == 0
