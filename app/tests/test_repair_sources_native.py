# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import io
import os
from pathlib import Path
import struct
import tempfile
from unittest.mock import patch
import wave
from core.audio import repair_sources as module
from core.audio.repair_input import text_source


def test_stamps_exact_negative_epoch_and_error_order():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);paths=[]
        for i in range(32):
            path=root/(str(i)+'\u53d7\u4fe1.raw');path.write_bytes(b'x'*i)
            os.utime(path,ns=(0,-1000000000+i*100));paths.append(path)
        expected=[(p.stat().st_size,p.stat().st_mtime_ns) for p in paths]
        dll=module.library()
        with patch.object(module,'library',lambda:dll),patch.object(Path,'stat',side_effect=AssertionError('Python stat on native path')):
            assert module.source_stamps(paths)==expected
        assert module.source_stamps([root])==[(root.stat().st_size,root.stat().st_mtime_ns)]
        missing=root/'missing'
        try:module.source_stamps([paths[0],missing,paths[1]])
        except FileNotFoundError as exc:assert exc.filename==str(missing)
        else:raise AssertionError('missing source accepted')
        with patch.object(module,'library',lambda:None):assert module.source_stamps(paths)==expected


def test_canonical_wav_and_junk_chunk_native():
    from test_repair_output_native import make_recording
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);paths=make_recording(root)
        assert module.wave_frames(paths[2])==24*640
        data=paths[2].read_bytes();junk=b'JUNK'+struct.pack('<I',3)+b'abc\0'
        alternate=data[:4]+struct.pack('<I',len(data)-8+len(junk))+data[8:12]+junk+data[12:]
        paths[2].write_bytes(alternate)
        assert module.wave_frames(paths[2])==24*640
        with wave.open(str(paths[2]),'rb') as reader:assert reader.getnframes()==24*640
        with patch.object(module,'library',lambda:object()):assert module.wave_frames(paths[2]) is None
        paths[2].write_bytes(b'invalid')
        assert module.wave_frames(paths[2]) is None


def test_text_decoding_newline_and_bom_contract():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'edu.jsonl'
        for data in (b'one\rtwo\r\nthree\n', '日本語😀\n'.encode('utf-8'),b'\xef\xbb\xbf{}\n',b'bad\xffutf8'):
            path.write_bytes(data)
            with path.open(encoding='utf-8') as source:
                try:expected=list(source)
                except UnicodeDecodeError:expected=None
            with text_source(path) as source:
                if expected is None:
                    try:list(source)
                    except UnicodeDecodeError:pass
                    else:raise AssertionError('invalid UTF8 accepted')
                else:assert list(source)==expected


def test_real_repair_source_adapters_match_reference_both_engines():
    from test_repair_output_native import make_recording
    from core.audio.recording_repair import repair_key_waiting_wav
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);native=module.library
        for engine in ('auto','koeori-c'):
            results=[]
            for mode in (0,1):
                target=root/(engine+str(mode));target.mkdir();paths=make_recording(target)
                with patch.object(module,'library',native if mode==0 else lambda:None):
                    assert repair_key_waiting_wav(*paths,12345,{'playback_engine':engine,'speaker_agc':False})
                results.append((paths[1].read_bytes(),paths[2].read_bytes()))
            assert results[0]==results[1],engine


def test_changed_edu_is_detected_before_publication():
    from test_repair_output_native import make_recording
    from core.audio.recording_repair import repair_key_waiting_wav
    from core.audio.voice_playback import VoicePlayback
    from core.audio.native_playback import NativePlayback
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);paths=make_recording(root);before=[p.read_bytes() for p in paths]
        changed=[]
        def hooked(original):   # whichever decoder the repair uses (C NativePlayback or VoicePlayback)
            def decode(self,*args,**kwargs):
                result=original(self,*args,**kwargs)
                if not changed:
                    changed.append(True)
                    with paths[1].open('ab') as source:source.write(b'\n')
                return result
            return decode
        with patch.object(VoicePlayback,'decode',hooked(VoicePlayback.decode)),\
                patch.object(NativePlayback,'decode',hooked(NativePlayback.decode)),\
                patch.object(NativePlayback,'repair_frame_api',lambda self,options:None):   # the hook needs decode()
            try:repair_key_waiting_wav(*paths,12345,{'speaker_agc':False})
            except ValueError as exc:assert 'changed during key restoration' in str(exc)
            else:raise AssertionError('changed EDU published')
        assert paths[0].read_bytes()==before[0] and paths[2].read_bytes()==before[2]
        assert paths[1].read_bytes()==before[1]+b'\n' and not list(root.glob('*.tmp'))


if __name__=='__main__':
    test_stamps_exact_negative_epoch_and_error_order()
    test_canonical_wav_and_junk_chunk_native()
    test_text_decoding_newline_and_bom_contract()
    test_real_repair_source_adapters_match_reference_both_engines()
    test_changed_edu_is_detected_before_publication()
    print('repair source stamps, WAV format fallback, UTF8/newlines and changed source rejection: passed')
