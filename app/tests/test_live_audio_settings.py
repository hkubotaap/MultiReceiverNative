# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import importlib.util
import io
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

from core.analysis import neural_vocoder
from core.audio import worker_guard
from core.audio.pcm_replay import PcmReplayCall
from core.audio.recordings import AudioSettings
from test_native_controller import make_controller


def test_engine_and_playback_mode_persist_and_reach_the_audio_service(tmp_path):
    from core.ui.audio_settings import AudioSettingsFile
    from core.ui.controller import Preferences
    root = Path(__file__).resolve().parents[1]
    audio = AudioSettingsFile(root, Preferences(memory=True), path=tmp_path / 'audio_settings.json')
    controller = make_controller(tmp_path, mock=True, audio=audio)
    from core.audio.vocoders import catalog_snapshot
    deadline = time.monotonic() + 10
    while catalog_snapshot()[1] and time.monotonic() < deadline:
        time.sleep(.01)
    assert not catalog_snapshot()[1]
    controller._apply(dict(action='audio_engine', name='playback_engine', value='independent-c'))
    controller._apply(dict(action='audio_engine', name='ralcwi_playback_engine', value='codebook_slots'))
    controller._apply(dict(action='audio_playback_mode', value='sequential'))
    status = json.loads(controller.status_bytes[5:])['audio']
    assert status['playback_engine'] == 'independent-c'
    assert status['ralcwi_playback_engine'] == 'codebook_slots'
    assert status['playback_mode'] == 'sequential'
    settings = AudioSettings(controller.audio.path, tmp_path)
    assert settings.poll(0)['playback_engine'] == 'independent-c'
    assert settings.values['ralcwi_playback_engine'] == 'codebook_slots'
    assert settings.values['playback_mode'] == 'sequential'
    for request in (dict(action='audio_engine', name='playback_engine', value='unknown'),
                    dict(action='audio_engine', name='bad', value='auto'),
                    dict(action='audio_playback_mode', value='bad')):
        with pytest.raises(ValueError): controller._apply(request)


def test_catalog_explains_offline_only_engine_and_unavailable_selection_is_rejected(tmp_path):
    controller = make_controller(tmp_path, mock=True)
    rows = json.loads(controller.status_bytes[5:])['audio']['vocoders']['ambe']
    row = next(row for row in rows if row['id'] == 'ambe2-neurodec')
    assert row['available'] is False and '逐次復号API' in row['error']
    with pytest.raises(ValueError, match='逐次復号API'):
        controller._apply(dict(action='audio_engine', name='playback_engine', value='ambe2-neurodec'))


def test_memory_guard_keeps_headroom_and_allows_the_lighter_lut(monkeypatch):
    monkeypatch.setattr(worker_guard, 'system_memory', lambda: (4096 * 1024**2, 1100 * 1024**2))
    with pytest.raises(RuntimeError, match='メモリ'):
        worker_guard.check_worker_memory(768)
    worker_guard.check_worker_memory(128)


def test_stalled_live_worker_is_killed_and_unblocks_pipe_read():
    stopped = threading.Event()

    class Process:
        def poll(self): return 1 if stopped.is_set() else None
        def kill(self): stopped.set()

    worker = neural_vocoder.Worker.__new__(neural_vocoder.Worker)
    worker.request_timeout = .05
    worker.process = Process()
    worker.process.stdout = SimpleNamespace(read=lambda size: b'' if stopped.wait(2) else b'x')
    worker.log = io.BytesIO()
    with pytest.raises(neural_vocoder.WorkerError, match='終了'):
        worker._read(1)
    assert stopped.is_set() and worker not in worker_guard._pending


def test_sequential_spool_reclaims_consumed_disk_space():
    call = PcmReplayCall(1)
    try:
        for _ in range(1000):
            call.append(bytes(7680))
            assert len(call.take_pending()) == 7680
            assert call._stream.seek(0, 2) == 0
        assert call.pending_bytes == 0
    finally:
        call.close()


def test_staged_ui_activates_on_next_launch(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'tools/run_native_receiver.py'
    spec = importlib.util.spec_from_file_location('test_receiver_launcher', source)
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    exe = tmp_path / 'multireceiver_native.exe'
    exe.write_bytes(b'previous')
    pending = tmp_path / 'pending'
    pending.mkdir()
    (pending / exe.name).write_bytes(b'updated')
    (pending / 'build.json').write_text('{"version": 2}')
    launcher.activate_staged_ui(exe)
    assert exe.read_bytes() == b'updated'
    assert not (pending / exe.name).exists()
    assert json.loads(exe.with_name('build.json').read_text()) == {'version': 2}
