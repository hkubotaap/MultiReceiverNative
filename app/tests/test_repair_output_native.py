# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
import json
from pathlib import Path
import struct
import tempfile
from unittest.mock import patch
import wave
import numpy as np
from core.audio import repair_output as module


def test_buffer_boundaries_unicode_and_final_bytes_match_wave():
    rng=np.random.default_rng(215)
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);paths=[(root/(name+'.edu'),root/(name+'.wav')) for name in ('native','reference')]
        chunks=[rng.integers(-32768,32768,n,dtype=np.int16).tobytes() for n in (0,1,31,640,32768,65537,7)]
        lines=['header\n','\u53d7\u4fe1\U0001f600\r\n',('a'*65535)+'\n',('b'*131073)+'\n','last']
        for mode,(edu,wav) in enumerate(paths):
            with patch.object(module,'library',module.library if mode==0 else lambda:None):
                with module.repair_outputs(edu,wav) as (metadata,output):
                    if mode==0:assert isinstance(output,module.Wave)
                    output.setnchannels(1);output.setsampwidth(2);output.setframerate(8000)
                    for chunk in chunks:output.writeframesraw(bytearray(chunk))
                    for line in lines:assert metadata.write(line)==len(line)
        assert paths[0][0].read_bytes()==paths[1][0].read_bytes()
        assert paths[0][1].read_bytes()==paths[1][1].read_bytes()
        with wave.open(str(paths[0][1]),'rb') as reader:
            assert reader.readframes(reader.getnframes())==b''.join(chunks)


def test_empty_output_and_abort_close_all_handles():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);edu,wav=root/'stage.edu',root/'stage.wav'
        with module.repair_outputs(edu,wav) as (metadata,output):
            output.setnchannels(1);output.setsampwidth(2);output.setframerate(8000)
        assert wav.stat().st_size==44 and edu.read_bytes()==b''
        try:
            with module.repair_outputs(edu,wav) as (metadata,output):
                output.writeframesraw(b'ab'*100)
                metadata.write('unpublished\n')
                raise ValueError('decode failure')
        except ValueError:pass
        else:raise AssertionError('body error ignored')
        edu.unlink();wav.unlink()  # Duplicate handles must already be closed.
        try:output.writeframesraw(b'ab')
        except ValueError:pass
        else:raise AssertionError('closed writer accepted data')


def test_readonly_finish_failure_and_poisoned_context():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);wav,edu=root/'wav',root/'edu'
        wav.write_bytes(b'original WAV');edu.write_bytes(b'original EDU')
        with wav.open('rb') as w,edu.open('rb') as e:
            output=module.Output(module.library(),w,e)
            try:
                output.write('pcm',b'ab'*640)
                output.write('text',b'metadata\n')
                try:output.finish()
                except OSError:pass
                else:raise AssertionError('readonly finish succeeded')
                try:output.write('pcm',b'ab')
                except ValueError:pass
                else:raise AssertionError('failed context reused')
            finally:output.destroy()
        assert wav.read_bytes()==b'original WAV' and edu.read_bytes()==b'original EDU'


def make_recording(root,frames=24,waiting=True):
    from core.crypto.pn_sequence import generate_pn_sequence_196
    from core.crypto.secret_voice import descramble_burst
    from vendor.ambe2 import bitio
    raw,edu,wav=(root/name for name in ('call.raw','call.jsonl','call.wav'))
    cipher=descramble_burst([bitio.info49_to_t49(bytes(7))]*4,generate_pn_sequence_196(12345))
    payload=b''.join(bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(bitio.t49_to_info49(x)))) for x in cipher)
    header=struct.pack('<8sqqII16sB3x',b'T98RAW03',351200000,0,4,9,b'CSM',2)
    raw.write_bytes(header+payload*frames)
    rows=[{'type':'header','csm':'\u53d7\u4fe1'}]
    for i in range(frames):
        rows.append({'type':'frame','F':1,'seq':i,'missed':0,'rich':{'F':1,'parityOK':True,'M':3},
            'sacch':{'crcOK':True,'userCode':137,'callStat':1,'msgType':1},
            'playback':{'actions':['FORCED_MUTE']*4,'reason':'Key required' if waiting else 'Playing'}})
    edu.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows),encoding='utf-8')
    with wave.open(str(wav),'wb') as writer:
        writer.setnchannels(1);writer.setsampwidth(2);writer.setframerate(8000)
        writer.writeframes(b'\0'*(frames*640*2))
    return raw,edu,wav


def test_real_repair_matches_reference_for_default_and_koeori_c():
    from core.audio.recording_repair import repair_key_waiting_wav
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        for engine in ('auto','koeori-c'):
            result=[]
            for mode in (0,1):
                path=root/(engine+str(mode));path.mkdir();paths=make_recording(path)
                raw_before=paths[0].read_bytes()
                with patch.object(module,'library',module.library if mode==0 else lambda:None):
                    assert repair_key_waiting_wav(*paths,12345,{'playback_engine':engine,'speaker_agc':False,'noise_suppression':False})
                assert paths[0].read_bytes()==raw_before and not list(path.glob('*.tmp'))
                result.append((paths[1].read_bytes(),paths[2].read_bytes()))
            assert result[0]==result[1],engine


def test_invalid_metadata_keeps_original_files_and_no_wait_is_noop():
    from core.audio.recording_repair import repair_key_waiting_wav
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);paths=make_recording(root,waiting=False)
        before=[p.read_bytes() for p in paths]
        assert not repair_key_waiting_wav(*paths,12345,{'speaker_agc':False})
        assert [p.read_bytes() for p in paths]==before and not list(root.glob('*.tmp'))
        with paths[1].open('a',encoding='utf-8') as source:source.write('{broken json\n')
        before=[p.read_bytes() for p in paths]
        try:repair_key_waiting_wav(*paths,12345,{'speaker_agc':False})
        except ValueError:pass
        else:raise AssertionError('invalid metadata accepted')
        assert [p.read_bytes() for p in paths]==before and not list(root.glob('*.tmp'))


def test_mutable_pending_pcm_is_frozen_and_old_capability_falls_back():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);edu,wav=root/'stage.edu',root/'stage.wav'
        with module.repair_outputs(edu,wav) as (metadata,output):
            data=bytearray(b'ABCD');output.writeframesraw(data);data[:]=b'XXXX'
            metadata.write('row\n')
        with wave.open(str(wav),'rb') as reader:assert reader.readframes(2)==b'ABCD'
        old=type('OldDll',(),{'listening_dsp_repair_output_create':None})()
        with patch.object(module,'library',lambda:old):
            with module.repair_outputs(edu,wav) as (metadata,output):
                assert not isinstance(output,module.Wave)
                output.setnchannels(1);output.setsampwidth(2);output.setframerate(8000)
                output.writeframesraw(b'ab');metadata.write('old adapter\n')
        with wave.open(str(wav),'rb') as reader:assert reader.readframes(1)==b'ab'


if __name__=='__main__':
    test_buffer_boundaries_unicode_and_final_bytes_match_wave()
    test_empty_output_and_abort_close_all_handles()
    test_readonly_finish_failure_and_poisoned_context()
    test_real_repair_matches_reference_for_default_and_koeori_c()
    test_invalid_metadata_keeps_original_files_and_no_wait_is_noop()
    test_mutable_pending_pcm_is_frozen_and_old_capability_falls_back()
    print('buffered repair outputs, exact WAV/UTF8-CRLF EDU, default/Koeori repair and abort: passed')
