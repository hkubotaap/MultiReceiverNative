# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Captured inverse-polarity frames must survive RF, protocol, and persistence."""
from dataclasses import replace
import json
from pathlib import Path
import time

import numpy as np
import pytest

from test_sync_vectorized import block_module
from core.audio.recordings import CallRecording, RecordingWorker
from core.audio.voice_playback import VoicePlayback
from core.analysis.recording_quality import parse_summary
from core.protocol.dewhiten import dewhiten, dewhiten_soft
from core.protocol.frame_layout import (decode_soft_symbols, encode_soft_symbols,
                                        parse_frame_symbols, soft_bit_values, split_soft_bits)
from core.protocol.pich import decode_sync_pich
from core.protocol.rich import decode_rich
from core.protocol.sacch import decode_sacch
from core.protocol.voice_codec import RALCWI, RALCWI_STATUS, UnsupportedVoiceCodecError
from ipc.message_schema import FRAME_FLAG_INVERTED, FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_FLYWHEEL, FramePacket
from post_decode import read_raw


@pytest.fixture
def captured():
    return json.loads((Path(__file__).parent/"fixtures/ralcwi_ch15_frames.json").read_text(encoding="utf-8"))


def symbols(entry):
    bits=np.unpackbits(np.frombuffer(bytes.fromhex(entry["normalized_frame_hex"]),np.uint8))
    dibits=bits.reshape(-1,2) @ np.array([2,1])
    return np.array([1,3,-1,-3],np.float32)[dibits]


def fields(packet):
    from std_t98_multi_protocol_service import _decode_frame_fields
    hard,soft=_decode_frame_fields(packet)
    return hard,soft,decode_rich(hard["RICH"]),decode_sacch(hard["SACCH"],soft["SACCH"])


@pytest.mark.parametrize("vectorized",[False,True])
@pytest.mark.parametrize("chunk",[1,17,192,4096])
def test_scanner_detects_both_polarities_and_preserves_received_symbols(block_module,captured,vectorized,chunk):
    block=block_module.SyncWordCorrelator(1,error_threshold_ratio=.08)
    block.vectorized=vectorized
    normal=symbols(captured["frames"][1])
    inverse=-normal
    stream=np.concatenate([np.zeros(23),normal,inverse,normal,inverse,np.zeros(15)]).astype(np.float32)
    for start in range(0,len(stream),chunk):
        block.work([stream[start:start+chunk]],[])
    packets=block.transport.packets
    assert len(packets)==4
    assert [bool(p.flags & FRAME_FLAG_INVERTED) for p in packets]==[False,True,False,True]
    for packet,expected in zip(packets,[normal,inverse,normal,inverse]):
        np.testing.assert_array_equal(decode_soft_symbols(packet.symbols),expected)
    _,_,rich,sacch=fields(packets[1])
    assert rich["Parity_OK"] and rich["F"]==1
    assert sacch["CRC_OK"] and sacch["MakerCode"]==1


def test_captured_sync_burst_recovers_the_csm_after_polarity_normalization(captured):
    raw=-symbols(captured["frames"][0])
    packet=FramePacket(1,1,42,FRAME_FLAG_INVERTED|FRAME_FLAG_SOFT_SYMBOLS,encode_soft_symbols(raw),0)
    hard,soft,rich,_=fields(packet)
    assert rich["Parity_OK"] and rich["F"]==0
    pich=decode_sync_pich(hard,soft)
    assert pich["CRC_OK"] and pich["CSM"]==captured["csm"]


def test_inverted_flywheel_probe_keeps_its_polarity(block_module,captured):
    block=block_module.SyncWordCorrelator(1,error_threshold_ratio=.08)
    block.flywheel_probe=True
    inverse=-symbols(captured["frames"][1])
    missed=inverse.copy()
    missed[:10]+=.8  # outside the strict sync threshold, still the same frame clock
    block.work([np.concatenate([inverse,missed,inverse,np.zeros(194)]).astype(np.float32)],[])
    probes=[p for p in block.transport.packets if p.flags & FRAME_FLAG_FLYWHEEL]
    assert probes and all(p.flags & FRAME_FLAG_INVERTED for p in probes)
    assert any(fields(p)[3]["CRC_OK"] for p in probes)


def voice_packet(captured,monkeypatch,entry=1):
    import std_t98_multi_protocol_service as protocol
    raw=-symbols(captured["frames"][entry])
    packet=FramePacket(1,1,42,FRAME_FLAG_INVERTED|FRAME_FLAG_SOFT_SYMBOLS,encode_soft_symbols(raw),0)
    hard,soft,rich,sacch=fields(packet)
    def no_ambe(*args):
        raise AssertionError("RALCWI must not be processed by AMBE FEC")
    monkeypatch.setattr(protocol,"_soft_voice_fec",no_ambe)
    result=protocol._voice_burst(packet,42,hard,soft,rich,sacch,captured["csm"],0,0)
    assert result.quality["codec"]==RALCWI
    assert result.quality["crc_ok"]
    assert "soft_fec" not in result.quality
    # Keep the physical inverse-polarity frame for the recorded-frame debugger.
    rx_bits=np.unpackbits(np.frombuffer(bytes.fromhex(result.quality["frame_rx_hex"]),np.uint8))
    assert len(rx_bits)==384
    return result


def test_protocol_packet_keeps_codec_and_does_not_run_ambe_fec(captured,monkeypatch):
    packet=voice_packet(captured,monkeypatch)
    decoded=type(packet).decode(packet.encode())
    assert decoded.quality["codec"]==RALCWI
    assert decoded.payload==packet.payload and len(decoded.payload)==36
    assert decoded.quality["sacch"]["MakerCode"]==1


def test_decoder_never_instantiates_ambe_for_ralcwi_even_with_a_key(captured,monkeypatch):
    packet=voice_packet(captured,monkeypatch)
    playback=VoicePlayback()
    def no_engine(*args):
        raise AssertionError("AMBE engine must not be instantiated")
    monkeypatch.setattr(playback,"_engine",no_engine)
    pcm,_=playback.decode(packet,12345,{"listen_preserve_audio":True})
    assert len(pcm)==0  # one packet of look-ahead, without instantiating AMBE
    pcm,_=playback.decode(packet,12345,{"speaker_agc":False})
    assert len(pcm)==640
    assert '実機評価保留' in playback.last_reason
    assert playback.ralcwi_metadata['codec']=='ralcwi'


def test_ralcwi_recording_passes_filters_and_is_listed_without_a_silent_wav(tmp_path,captured,monkeypatch):
    from key_tool import read_header_info
    packet=voice_packet(captured,monkeypatch)
    now=time.time()
    recording=CallRecording(tmp_path,packet,351287500,now,.9,30,record_frame_bits=True)
    for index in range(12):
        recording.write(packet,np.zeros(640,np.int16),now+index*.08)
    recording.close()
    assert recording.kept and recording.path.is_file() and recording.edu_path.is_file()
    assert not recording.wav_path.exists()
    assert recording.path.name.endswith("_ralcwi.t98raw")
    assert recording.path.read_bytes()[49]==1
    assert read_header_info(str(recording.path))==(351287500,captured["csm"],False)
    rows=[json.loads(line) for line in recording.edu_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows)==12 and all(r["codec"]==RALCWI for r in rows)
    assert parse_summary(recording.edu_path)["mk"]==1
    with pytest.raises(UnsupportedVoiceCodecError,match="RALCWI"):
        read_raw(str(recording.path))
    assert not list((tmp_path/".pending").iterdir())


def test_codec_change_splits_a_recording_on_the_same_frequency(tmp_path,captured,monkeypatch):
    ral=voice_packet(captured,monkeypatch)
    ambe=replace(ral,quality={k:v for k,v in ral.quality.items() if k not in ("codec","polarity_inverted","codec_source")})
    worker=RecordingWorker()
    options={"data_dir":str(tmp_path),"frequencies":{"42":351287500}}
    now=time.time()
    worker.submit(ambe,np.zeros(640,np.int16),options,now)
    # A codec change is taken once it repeats (core/audio/call_boundary.py): two RALCWI bursts.
    worker.submit(ral,np.zeros(640,np.int16),options,now+.08)
    worker.submit(ral,np.zeros(640,np.int16),options,now+.16)
    worker.close()
    assert worker.error is None
    assert len(list((tmp_path/"raw").rglob("*.t98raw")))==2
    assert len(list((tmp_path/"rec").rglob("*.wav")))==2  # native RALCWI now has its own WAV


def test_one_burst_read_as_the_other_codec_does_not_split_the_call(tmp_path,captured,monkeypatch):
    ral=voice_packet(captured,monkeypatch)
    ambe=replace(ral,quality={k:v for k,v in ral.quality.items() if k not in ("codec","polarity_inverted","codec_source")})
    worker=RecordingWorker()
    options={"data_dir":str(tmp_path),"frequencies":{"42":351287500}}
    now=time.time()
    for index, packet in enumerate((ambe, ambe, ral, ambe, ambe)):
        worker.submit(packet,np.zeros(640,np.int16),options,now+index*.08)
    worker.close()
    assert worker.error is None
    assert len(list((tmp_path/"raw").rglob("*.t98raw")))==1


def test_other_sacch_message_does_not_split_the_ralcwi_call_or_change_privacy(tmp_path,captured,monkeypatch):
    packet=voice_packet(captured,monkeypatch)
    other=replace(packet,call_stat=1,quality={**packet.quality,"sacch":{
        **packet.quality["sacch"],"MsgType":10,"MakerCode":117,"CallStat":1}})
    worker=RecordingWorker()
    options={"data_dir":str(tmp_path),"frequencies":{"42":351287500}}
    now=time.time()
    worker.submit(packet,np.zeros(640,np.int16),options,now)
    worker.submit(other,np.zeros(640,np.int16),options,now+.08)
    worker.close()
    assert worker.error is None
    files=list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(files)==1 and files[0].read_bytes()[48]==1


def test_sacch_message_type_1_sets_the_privacy_flag(tmp_path,captured,monkeypatch):
    packet=voice_packet(captured,monkeypatch)
    secret=replace(packet,call_stat=1,quality={**packet.quality,"sacch":{
        **packet.quality["sacch"],"MsgType":1,"CallStat":1}})
    worker=RecordingWorker()
    options={"data_dir":str(tmp_path),"frequencies":{"42":351287500}}
    worker.submit(secret,np.zeros(640,np.int16),options,time.time())
    worker.close()
    assert worker.error is None
    files=list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(files)==1 and files[0].read_bytes()[48]==2
