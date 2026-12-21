# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""A stopped input must never turn old pre-roll into a new call's radio audio."""
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest

from core.audio import radio_reference as radio
from test_radio_reference import open_input
from test_ralcwi_radio_playback import save_wav
from test_key_tool_ui import tool
from test_ralcwi_receive import captured, voice_packet
import key_tool
from core.audio.recordings import CallRecording
from core.protocol.voice_codec import UnsupportedVoiceCodecError, RALCWI_RECORDING_MESSAGE


def timed_wav(tmp_path, *, rf_begin=10_500_000_000, rf_end=11_000_000_000):
    path=tmp_path/'call_radio.wav'
    save_wav(path,np.ones(16000,np.int16),rate=8000)
    path.with_suffix('.json').write_text(json.dumps(dict(sample_rate=8000,samples=16000,
        first_sample=0,anchors=[[16000,12_000_000_000]],frames=[[0,rf_begin],[1,rf_end]])))
    return path


def test_known_stale_preroll_is_not_playable_and_does_not_fall_back(tmp_path):
    path=timed_wav(tmp_path,rf_begin=34_010_000_000_000,rf_end=34_011_000_000_000)
    assert '受信時刻' in radio.radio_recording_problem(path)
    with pytest.raises(ValueError,match='受信時刻'):
        radio.read_recorded_radio(path)


def test_clock_covering_rf_interval_remains_playable(tmp_path):
    path=timed_wav(tmp_path)
    assert radio.radio_recording_problem(path) is None
    assert len(radio.read_recorded_radio(path)[0])==16000


def test_incomplete_tail_is_reported(tmp_path):
    path=timed_wav(tmp_path,rf_end=13_000_000_000)
    assert '記録不足' in radio.radio_recording_problem(path)


def test_recovered_reference_is_preferred_without_deleting_original(tmp_path):
    raw=tmp_path/'raw/2026-11-04/call_ralcwi.t98raw'
    original=tmp_path/'rec/2026-11-04/call_ralcwi_radio.wav'
    recovered=original.with_name('call_ralcwi_radio_recovered.wav')
    save_wav(original,np.ones(8,np.int16))
    save_wav(recovered,np.full(8,2,np.int16))
    assert radio.recorded_radio_path(raw)==recovered
    assert original.exists()


def test_stalled_source_never_saves_or_monitors_old_ring(tmp_path,monkeypatch):
    now=[100.]
    monkeypatch.setattr(radio.time,'monotonic',lambda:now[0])
    source,stream=open_input()
    stream.feed(np.ones(800,np.int16))
    now[0]+=radio.INPUT_STALE_SECONDS+.1
    assert source.take(42)==b''
    with pytest.raises(ValueError,match='停止'):
        source.begin(tmp_path/'stale_radio.wav',{})
    assert not (tmp_path/'stale_radio.wav').exists()
    source.close()


def test_switch_closes_stalled_input_and_retries_after_delay():
    opened=[]
    def opener(key,channel_mode):
        source=SimpleNamespace(device_key=key,channel_mode=channel_mode,
            service=lambda:None,close=lambda:None,stalled=lambda now:now>=3.)
        opened.append(source)
        return source
    switch=radio.RadioInputSwitch(opener)
    options={'radio_input':True}
    assert switch.update(options,0) is opened[0]
    assert switch.update(options,3) is None and '停止' in switch.error
    assert switch.update(options,4) is None and len(opened)==1
    assert switch.update(options,3+radio.RETRY_SECONDS) is opened[1]


def test_library_does_not_autoplay_known_stale_radio(tool,tmp_path,captured,monkeypatch):
    monkeypatch.setattr(key_tool, 'ralcwi_decode_enabled', lambda _: False)
    packet=voice_packet(captured,monkeypatch)
    rec=CallRecording(tmp_path,packet,351287500,time.time())
    rec.write(packet,np.zeros(640,np.int16),time.time())
    rec.close()
    target=rec.final_paths[2].with_name(rec.path.stem+'_radio.wav')
    save_wav(target,np.ones(16000,np.int16),rate=8000)
    target.with_suffix('.json').write_text(json.dumps(dict(sample_rate=8000,samples=16000,
        first_sample=0,anchors=[[16000,12_000_000_000]],frames=[[0,34_010_000_000_000]])))
    tool._load_autoplay=True
    monkeypatch.setattr(tool,'_play_ralcwi_preview',lambda:pytest.fail('stale audio must not autoplay'))
    tool._file_load_failed(tool._file_gen,str(rec.path),UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE))
    assert '録音不備' in tool.playbtn.cget('text')
    assert '受信時刻' in tool.play_source.cget('text')
