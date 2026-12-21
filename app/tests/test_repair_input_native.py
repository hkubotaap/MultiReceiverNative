# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import io
from pathlib import Path
import tempfile
from unittest.mock import patch
from core.audio import repair_input as module


def test_chunk_reads_exact_eof_and_growth_visible():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'\u53d7\u4fe1.raw';payload=bytes(range(256))*1000+b'tail'
        path.write_bytes(payload)
        with module.raw_source(path) as candidate,path.open('rb') as reference:
            assert isinstance(candidate.raw,module.Reader)
            for size in (0,52,36,1,8191,8192,65537,36,1):assert candidate.read(size)==reference.read(size)
            assert candidate.read()==reference.read() and candidate.read(1)==b''
            with path.open('ab') as writer:writer.write(b'new bytes')
            assert candidate.read(1)==reference.read(1)==b'n'
            assert candidate.read()==reference.read()==b'ew bytes'
        path.unlink()


def test_duplicate_handle_lifetime_and_read_failure_no_fallback():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'raw';path.write_bytes(b'payload')
        source=path.open('rb',buffering=0);raw=module.Reader(source,module.library());source.close()
        with io.BufferedReader(raw) as reader:assert reader.read()==b'payload'
        assert raw.closed
        with path.open('ab',buffering=0) as source:
            raw=module.Reader(source,module.library())
            try:
                try:raw.readinto(bytearray(10))
                except OSError:pass
                else:raise AssertionError('write-only native handle read succeeded')
            finally:raw.close()
        assert path.read_bytes()==b'payload'


def test_old_dll_and_zero_readinto():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'raw';path.write_bytes(b'bytes')
        for dll in (None,object()):
            with patch.object(module,'library',lambda:dll):
                with module.raw_source(path) as source:assert source.read()==b'bytes'
        with path.open('rb',buffering=0) as source:
            raw=module.Reader(source,module.library())
            try:assert raw.readinto(bytearray())==0
            finally:raw.close()


def test_real_repair_both_engines_byte_exact():
    from test_repair_output_native import make_recording
    from core.audio.recording_repair import repair_key_waiting_wav
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);native=module.library
        for engine in ('auto','koeori-c'):
            results=[]
            for mode in (0,1):
                target=root/(engine+str(mode));target.mkdir();paths=make_recording(target)
                original=paths[0].read_bytes()
                with patch.object(module,'library',native if mode==0 else lambda:None):
                    assert repair_key_waiting_wav(*paths,12345,{'playback_engine':engine,'speaker_agc':False})
                assert paths[0].read_bytes()==original and not list(target.glob('*.tmp'))
                results.append((paths[1].read_bytes(),paths[2].read_bytes()))
            assert results[0]==results[1],engine


def test_partial_tail_and_growth_during_decode_preserve_original_outputs():
    from test_repair_output_native import make_recording
    from core.audio.recording_repair import repair_key_waiting_wav
    from core.audio.voice_playback import VoicePlayback
    for grow in (False,True):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);paths=make_recording(root)
            before=[p.read_bytes() for p in paths]
            from core.audio.native_playback import NativePlayback
            changed=[]
            def hooked(original):   # whichever decoder the repair uses (C NativePlayback or VoicePlayback)
                def decode(self,*args,**kwargs):
                    result=original(self,*args,**kwargs)
                    if grow and not changed:
                        changed.append(True)
                        with paths[0].open('ab') as source:source.write(b'x')
                    return result
                return decode
            if not grow:
                with paths[0].open('ab') as source:source.write(b'x')
            with patch.object(VoicePlayback,'decode',hooked(VoicePlayback.decode)),\
                    patch.object(NativePlayback,'decode',hooked(NativePlayback.decode)),\
                    patch.object(NativePlayback,'repair_frame_api',lambda self,options:None):   # the hook needs decode()
                try:repair_key_waiting_wav(*paths,12345,{'speaker_agc':False})
                except ValueError as exc:assert 'timeline' in str(exc) or 'mismatch' in str(exc)
                else:raise AssertionError('trailing byte ignored')
            assert [p.read_bytes() for p in paths[1:]]==before[1:]
            assert paths[0].read_bytes()==before[0]+b'x' and not list(root.glob('*.tmp'))


def test_truncated_last_frame_rejected_without_publication():
    from test_repair_output_native import make_recording
    from core.audio.recording_repair import repair_key_waiting_wav
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);paths=make_recording(root)
        paths[0].write_bytes(paths[0].read_bytes()[:-1])
        before=[p.read_bytes() for p in paths]
        try:repair_key_waiting_wav(*paths,12345,{'speaker_agc':False})
        except ValueError as exc:assert 'mismatch' in str(exc)
        else:raise AssertionError('partial final frame ignored')
        assert [p.read_bytes() for p in paths]==before and not list(root.glob('*.tmp'))


if __name__=='__main__':
    test_chunk_reads_exact_eof_and_growth_visible()
    test_duplicate_handle_lifetime_and_read_failure_no_fallback()
    test_old_dll_and_zero_readinto()
    test_real_repair_both_engines_byte_exact()
    test_partial_tail_and_growth_during_decode_preserve_original_outputs()
    test_truncated_last_frame_rejected_without_publication()
    print('native RAW reads, EOF growth, duplicate lifetime, both repair engines and tail rejection: exact')
