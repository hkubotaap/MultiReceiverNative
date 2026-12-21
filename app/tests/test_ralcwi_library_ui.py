# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI records remain selectable without starting AMBE audio/search."""
import json
import time
from tkinter import filedialog, simpledialog
from types import SimpleNamespace

import numpy as np
import pytest

import key_tool
from test_key_tool_ui import tool
from test_ralcwi_receive import captured, voice_packet
from core.audio.recordings import CallRecording
from core.protocol.voice_codec import UnsupportedVoiceCodecError, RALCWI_RECORDING_MESSAGE


def test_library_keeps_the_ralcwi_record_context_and_explains_audio_support(tool,tmp_path,captured,monkeypatch):
    packet=voice_packet(captured,monkeypatch)
    now=time.time()
    recording=CallRecording(tmp_path,packet,351287500,now)
    recording.write(packet,np.zeros(640,np.int16),now)
    recording.close()
    path=str(recording.path)
    tool._loading_path=path
    tool._file_load_failed(tool._file_gen,path,UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE))
    assert tool.curpath==path
    assert tool.frames is None
    assert tool.csm==captured["csm"]
    assert "RALCWI" in tool.info.cget("text")
    assert "200100001" in tool.info.cget("text")
    assert "RALCWIで再生" in tool.playbtn.cget("text")
    assert str(tool.playbtn.cget("state")) == "normal"
    assert str(tool.plain_btn.cget("state")) == "disabled"
    tool._update_time()
    assert tool.play_source.cget("text") == key_tool.ralcwi_label()


@pytest.mark.parametrize("rendered", [0, 8])
def test_test_synthesis_uses_labelled_output_and_explains_empty_results(tool, monkeypatch, rendered):
    tool.curpath = tool._ralcwi_path = "ralcwi.t98raw"
    played = []
    tool._render_and_play = lambda pcm, rate=8000: played.append((pcm, rate))
    monkeypatch.setattr(key_tool, "render_ralcwi_recording", lambda *a, **k:
        (np.ones(640*rendered, np.int16), {"valid": rendered, "packets": 8, "concealed": 0, "voiced_subframes": 4*rendered,
                                           "sample_rate": 8000, "edu": True,
                                           "subframe_actions": ["RESEARCH_VOICE"]*4*rendered}))
    monkeypatch.setattr(key_tool.threading, "Thread",
                        lambda **kw: SimpleNamespace(start=kw["target"]))
    tool._post = lambda fn: fn()
    tool._toggle_play()
    assert not tool._render_pending
    assert tool.play_source.cget("text") == key_tool.ralcwi_label()
    assert bool(played) == bool(rendered)
    if rendered:
        # As AMBE+2's 通常の試聴処理: the decoded 8 kHz PCM after the CRCエラー音声 mode.
        assert played[0][1] == 8000 and len(played[0][0]) == 640*rendered
    else:
        assert "再生できる区間がありません" in tool.statusvar.get()


def test_completed_preview_does_not_play_after_a_different_recording_is_selected(tool, monkeypatch):
    tool.curpath = tool._ralcwi_path = "old.t98raw"
    pending, played = [], []
    tool._post = pending.append
    tool._render_and_play = lambda *a: played.append(a)
    monkeypatch.setattr(key_tool, "render_ralcwi_recording", lambda *a, **k:
        (np.ones(640, np.int16), {"valid": 3, "packets": 3, "concealed": 0, "voiced_subframes": 4,
                                  "sample_rate": 8000, "edu": True}))
    monkeypatch.setattr(key_tool.threading, "Thread",
                        lambda **kw: SimpleNamespace(start=kw["target"]))
    tool._play_ralcwi_preview()
    tool._stop_play()
    tool.curpath = "new.t98raw"
    for fn in pending:
        fn()
    assert played == []


def test_double_click_requests_pitch_preview_without_ambe_or_key_search(tool, monkeypatch, tmp_path, captured):
    packet = voice_packet(captured, monkeypatch)
    now = time.time()
    recording = CallRecording(tmp_path, packet, 351287500, now)
    recording.write(packet, np.zeros(640, np.int16), now)
    recording.close()
    path = str(recording.path)
    tool._loading_path = path
    tool._load_autoplay = True
    played = []
    tool._play_ralcwi_preview = lambda: played.append(tool.curpath)
    tool._file_load_failed(tool._file_gen, path, UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE))
    assert played == [path]
    tool._replay_loaded()
    assert played == [path, path]


def _ralcwi_recording(tmp_path, packet, now, secret):
    recording = CallRecording(tmp_path, packet, 351287500, now)
    recording.write(packet, np.zeros(640, np.int16), now)
    recording.close()
    data = bytearray(recording.path.read_bytes())
    data[48] = 2 if secret else 1          # header secret flag (CallStat 1 = 秘話)
    recording.path.write_bytes(bytes(data))
    return str(recording.path)


def test_secret_ralcwi_can_be_filtered_and_is_labelled(tool, tmp_path, captured, monkeypatch):
    packet = voice_packet(captured, monkeypatch)
    now = time.time()
    secret = _ralcwi_recording(tmp_path/"a", packet, now, True)
    plain = _ralcwi_recording(tmp_path/"b", packet, now+1, False)
    ambe = str(tmp_path/"20261101_120000_000000_ch42_351287500_abcdef012345.t98raw")
    assert tool._file_field(secret, "codec") == "RALCWI"
    assert tool._file_field(ambe, "codec") == "AMBE"
    only = {"secret": ("inc", {True}), "codec": ("inc", {"RALCWI"})}
    assert tool._passes_filters(secret, only, None, None, None)
    assert not tool._passes_filters(plain, only, None, None, None)
    assert tool._row_details(secret)["secret"] == "RALCWI・秘話"
    assert tool._row_details(plain)["secret"] == "RALCWI・平文"
    assert key_tool.CODEC_VALUES == ("AMBE", "RALCWI")


def test_native_playback_does_not_substitute_a_paired_radio_recording(tool, tmp_path, captured, monkeypatch):
    packet = voice_packet(captured, monkeypatch)
    rec = CallRecording(tmp_path, packet, 351287500, time.time())
    rec.write(packet, np.zeros(640, np.int16), time.time())
    rec.close()
    monkeypatch.setattr(key_tool, 'ralcwi_decode_enabled', lambda _: True)
    monkeypatch.setattr(key_tool, 'recorded_radio_path', lambda *a: tmp_path/'radio.wav')
    monkeypatch.setattr(key_tool, 'read_recorded_radio', lambda *a: pytest.fail('radio audio substituted for native'))
    monkeypatch.setattr(key_tool, 'render_ralcwi_recording', lambda *a, **kw:
                        (np.ones(640, np.int16), dict(valid=1, packets=1, concealed=0,
                                                    voiced_subframes=4, sample_rate=8000, edu=True)))
    monkeypatch.setattr(key_tool.threading, 'Thread', lambda **kw: SimpleNamespace(start=kw['target']))
    tool._post = lambda fn: fn()
    played=[]
    tool._render_and_play = lambda pcm, rate=8000: played.append((pcm, rate))
    tool._file_load_failed(tool._file_gen, str(rec.path), UnsupportedVoiceCodecError(RALCWI_RECORDING_MESSAGE))
    assert 'RALCWIで再生' in tool.playbtn.cget('text')
    tool._toggle_play()
    assert len(played)==1 and played[0][1]==8000
    assert tool.play_source.cget('text') == key_tool.ralcwi_label()


def test_entered_ralcwi_key_runs_and_labels_the_explicit_trial(tool, monkeypatch, tmp_path):
    tool.curpath = tool._ralcwi_path = "ralcwi.t98raw"
    tool.keyvar.set(2)
    tool.livevar.set(True)
    calls = []

    def render(path, *, cancelled, options, trial_key):
        calls.append((path, trial_key))
        return np.ones(640, np.int16), dict(valid=1, packets=1, concealed=0,
                                            voiced_subframes=4, sample_rate=8000, edu=True)

    monkeypatch.setattr(key_tool, 'render_ralcwi_recording', render)
    monkeypatch.setattr(key_tool.threading, 'Thread', lambda **kw: SimpleNamespace(start=kw['target']))
    tool._post = lambda fn: fn()
    tool._render_and_play = lambda pcm: None
    tool._set_search_state(False, "")
    tool.ralcwi_trial_btn.invoke()
    assert calls == [("ralcwi.t98raw", 2)]
    tool._update_time()
    assert "試験試聴 00002" in tool.play_source.cget("text")
    assert tool._last_ralcwi_trial == (tool._file_gen, 2)
    tool._ralcwi_key_report = (tool._file_gen, {"recording": tool.curpath, "key_recovered": False})
    saved = tmp_path / "privacy.json"
    monkeypatch.setattr(simpledialog, 'askstring', lambda *a, **kw: '')
    monkeypatch.setattr(filedialog, 'asksaveasfilename', lambda **kw: str(saved))
    tool._set_search_state(False, "")
    tool.ralcwi_report_btn.invoke()
    result = json.loads(saved.read_text(encoding="utf-8"))
    assert result["trial_key"] == "00002" and result["trial_reference_key"] == "00001"
    assert "user_confirmed_key" not in result

def _rendered(actions):
    pcm = np.full(160*len(actions), 1000, np.int16)
    return pcm, {"valid": actions.count("RESEARCH_VOICE")//4, "packets": len(actions)//4, "concealed": 0,
                 "voiced_subframes": 4, "sample_rate": 8000, "edu": True, "subframe_actions": actions}


def test_ralcwi_normal_listening_supports_crc_modes_and_reapply(tool, monkeypatch):
    """AMBE+2 parity: the CRCエラー音声 modes act on research-concealed/muted RALCWI audio."""
    tool.curpath = tool._ralcwi_path = "ralcwi.t98raw"
    tool.livevar.set(False)
    actions = ["RESEARCH_VOICE"]*4 + ["CONCEALED"]*4 + ["RESEARCH_VOICE"]*4 + ["FORCED_MUTE"]*4
    monkeypatch.setattr(key_tool, "render_ralcwi_recording", lambda *a, **k: _rendered(actions))
    monkeypatch.setattr(key_tool.threading, "Thread", lambda **kw: SimpleNamespace(start=kw["target"]))
    tool._post = lambda fn: fn()
    played = []
    tool._render_and_play = lambda pcm, rate=8000: played.append(np.asarray(pcm))
    tool.crcvar.set(dict(key_tool.CRC_MODES)["mute"])
    tool._play_ralcwi_preview()
    assert tool._cur_quality == [(True, [True]*4), (False, [True]*4), (True, [True]*4), (True, [False]*4)]
    out = played[-1]
    assert np.all(out[640:1280] == 0) and np.any(out[:640] != 0)      # concealed frame muted
    assert "検査不成立・補間" in tool.statusvar.get()
    tool.crcvar.set(dict(key_tool.CRC_MODES)["skip"])
    tool._reapply_crc()                                                  # re-apply without re-decoding
    assert len(played[-1]) == 3*640                                       # concealed frame removed; muted frame stays silent
    assert tool._cur_raw_pcm is not None and tool._cur_pcm is not None   # AI強調 uses this PCM


def test_ralcwi_receiver_processing_uses_the_live_chain(tool, monkeypatch):
    tool.curpath = tool._ralcwi_path = "ralcwi.t98raw"
    tool.livevar.set(True)
    frames = [[bytes(9)]*4]*3
    monkeypatch.setattr("core.analysis.ralcwi_recording.read_frames", lambda path: frames)
    monkeypatch.setattr(key_tool, "render_ralcwi_recording", lambda *a, **k: pytest.fail("normal path used"))
    calls = []
    tool._play_key_live = lambda key, gen, frames=None: calls.append((key, gen, frames))
    tool._play_ralcwi_preview()
    assert calls == [(0, tool._decode_gen, frames)]


def test_live_chain_renders_ralcwi_rows():
    """offline_render (受信と同じ処理) decodes RALCWI when the edu rows carry the codec."""
    from core.audio import ralcwi_codec
    from core.audio.offline_render import render
    encoder = ralcwi_codec.require().Encoder()
    t = np.arange(640*10)/8000
    pcm = 8000*sum(np.sin(2*np.pi*150*k*t)/k for k in range(1, 8))
    frames = [[p[i:i+9] for i in range(0, 36, 9)] for p in (encoder.encode(pcm[j:j+640]) for j in range(0, len(pcm), 640))]
    rows = [dict(type="frame", F=1, codec="ralcwi", missed=0, rich=dict(parityOK=True, M=3),
                 sacch=dict(crcOK=True, callStat=0, msgType=0)) for _ in frames]
    pcm8, pcm48 = render(frames, rows, 0, dict(ralcwi_decode=True, speaker_agc=False), secret=False)
    assert np.sqrt(np.mean(pcm8.astype(float)**2)) > 100 and len(pcm48) == 6*len(pcm8)
    # The look-ahead tail is flushed, as the receiver does when the call goes idle.
    assert len(pcm8) == len(frames)*640


@pytest.mark.parametrize("live", [False, True])
def test_changing_processing_options_rerenders_a_ralcwi_recording(tool, live):
    """RALCWI recordings load no AMBE+2 frames; option changes must still re-render them."""
    tool.curpath = tool._ralcwi_path = "ralcwi.t98raw"
    tool.frames = None
    tool.livevar.set(live)
    calls = []
    tool._play_ralcwi_preview = lambda: calls.append(tool.livevar.get())
    tool._live_changed()
    next(iter(tool.live_opt_vars.values())).set(True)
    tool._live_changed()
    assert calls == [live, live]
