# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import wave
import numpy as np
from core.audio import recordings,recording_writer
from ipc.message_schema import VoiceBurstPacket,VOICE_FORMAT_RAW_3600


def packet(**quality):
    return VoiceBurstPacket(1,2,0,0,1,VOICE_FORMAT_RAW_3600,bytes(range(9))*4,
                            {'crc_ok':True,'parity_ok':True,'mode':3,**quality})


def create_pair(root,minimum=0,crc=0):
    now=1796227200.125
    with patch.object(recordings.uuid,'uuid4',return_value=SimpleNamespace(hex='1'*32)):
        a=recordings.CallRecording(root/'native',packet(),351200000,now,min_duration_seconds=minimum,min_crc_percent=crc,record_frame_bits=True)
        with patch.object(recordings,'native_file',side_effect=lambda source,text=False:source),patch.object(recordings,'recording_wave',side_effect=lambda source:wave.open(source,'wb')):
            b=recordings.CallRecording(root/'reference',packet(),351200000,now,min_duration_seconds=minimum,min_crc_percent=crc,record_frame_bits=True)
    assert isinstance(a.raw,recording_writer.NativeFile) and isinstance(a.wav,recording_writer.NativeWave)
    return a,b,now


def compare_files(a,b):
    for x,y in zip((a.path,a.edu_path,a.wav_path),(b.path,b.edu_path,b.wav_path)):
        assert x.exists()==y.exists()
        if x.exists():assert x.read_bytes()==y.read_bytes(),x.suffix


def test_call_recording_bytes_and_live_wav_header_exact():
    rng=np.random.default_rng(81)
    with tempfile.TemporaryDirectory() as folder:
        a,b,now=create_pair(Path(folder))
        try:
            for i in range(180):
                p=replace(packet(csm='??ch03',missed=i%4,crc_ok=i%5!=0,
                    sacch={'MsgType':1,'UserCode':123,'MakerCode':9,'CallStat':0},
                    playback={'actions':['VOICE']*4,'reason':'??\n??'},frame_rx_hex='ab'*48),sequence=i)
                pcm=rng.integers(-32768,32768,int(rng.choice([0,160,640,1280,3200])),dtype=np.int16)
                a.write(p,pcm,now+i*.08);b.write(p,pcm,now+i*.08)
                compare_files(a,b)
                with wave.open(str(a.wav_path),'rb') as wav:
                    assert (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getnframes())==(1,2,8000,a.samples_written)
            a.close();b.close();compare_files(a,b)
            assert a.kept and b.kept
        finally:a.close(discard=True);b.close(discard=True)


def test_keep_discard_pending_and_empty_wav():
    for minimum,crc,frames,good in ((0,0,0,True),(1,0,2,True),(0,80,5,False),(0,80,5,True)):
        with tempfile.TemporaryDirectory() as folder:
            a,b,now=create_pair(Path(folder),minimum,crc)
            try:
                for i in range(frames):
                    p=packet(crc_ok=good)
                    a.write(p,np.zeros(640,np.int16),now+i*.08);b.write(p,np.zeros(640,np.int16),now+i*.08)
                a.close();b.close();compare_files(a,b)
                assert a.kept==b.kept
                if a.pending_dir:assert not a.pending_dir.exists() and not b.pending_dir.exists()
            finally:a.close(discard=True);b.close(discard=True)


def test_wrapper_failure_cleanup_and_fallback():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with patch.object(recordings,'native_file',side_effect=OSError('native setup failed')):
            try:recordings.CallRecording(root,packet(),351200000,1796227200.)
            except OSError:pass
            else:raise AssertionError('setup failure was suppressed')
        assert not list(root.rglob('*.t98raw')) and not list(root.rglob('*.jsonl')) and not list(root.rglob('*.wav'))
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'read-only';path.write_bytes(b'')
        stream=path.open('rb');writer=recording_writer.native_file(stream)
        assert isinstance(writer,recording_writer.NativeFile)
        try:
            try:writer.write(b'x')
            except OSError:pass
            else:raise AssertionError('readonly write accepted')
        finally:writer.close()
        assert path.read_bytes()==b''
    with tempfile.TemporaryFile() as stream,patch.object(recording_writer,'library',return_value=None):
        assert recording_writer.native_file(stream) is stream


def test_grouped_raw_failure_and_old_dll():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'raw';path.write_bytes(b'original')
        writer=recording_writer.native_file(path.open('rb'))
        try:
            try:recording_writer.write_raw_burst(writer,b'new',b'burst')
            except OSError:pass
            else:raise AssertionError('readonly grouped RAW accepted')
        finally:writer.close()
        assert path.read_bytes()==b'original'
        writer=recording_writer.native_file(path.open('r+b'))
        class OldDll:
            def __getattr__(self,name):
                if name=='listening_dsp_raw_append':raise AttributeError(name)
                return getattr(dll,name)
        dll=writer.dll;writer.dll=OldDll()
        try:
            recording_writer.write_raw_burst(writer,bytearray(b'NEW'),bytearray(b'burst'))
            assert writer.tell()==13
        finally:writer.close()
        assert path.read_bytes()==b'NEWginalburst'
        writer=recording_writer.native_file(path.open('r+b'))
        class FailedDll:
            def __getattr__(self,name):return getattr(dll,name)
            def listening_dsp_raw_append(self,*args):return 5
        writer.dll=FailedDll()
        try:
            with patch.object(writer,'seek',side_effect=AssertionError('failure replayed')):
                try:recording_writer.write_raw_burst(writer,b'BAD',b'bad')
                except OSError:pass
                else:raise AssertionError('native failure ignored')
        finally:writer.close()
        assert path.read_bytes()==b'NEWginalburst'
        try:recording_writer.write_raw_burst(writer,b'BAD',b'bad')
        except ValueError:pass
        else:raise AssertionError('closed file accepted')


if __name__=='__main__':
    test_call_recording_bytes_and_live_wav_header_exact()
    test_keep_discard_pending_and_empty_wav()
    test_wrapper_failure_cleanup_and_fallback()
    test_grouped_raw_failure_and_old_dll()
    print('RAW/UTF8-CRLF EDU/WAV exact, live headers, filtering/publish, setup failure: passed; normal exit')
