# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
import itertools
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
from core.audio import repair_publish as module
from core.audio import recordings


def files(root):
    paths=[root/name for name in ('\u97f3\u58f0.wav','meta.jsonl','voice.tmp','meta.tmp','backup.tmp')]
    for path,data in zip(paths,(b'original WAV',b'original EDU',b'new WAV',b'new EDU',b'')):path.write_bytes(data)
    return paths


def lock(path):
    kernel=ct.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.argtypes=[ct.c_wchar_p,ct.c_uint32,ct.c_uint32,ct.c_void_p,ct.c_uint32,ct.c_uint32,ct.c_void_p]
    kernel.CreateFileW.restype=ct.c_void_p
    kernel.CloseHandle.argtypes=[ct.c_void_p]
    handle=kernel.CreateFileW(str(path),0x80000000,3,None,3,0,None)
    assert handle!=ct.c_void_p(-1).value,ct.get_last_error()
    return kernel,handle


def test_route_cartesian_and_close_radio_order():
    for codec,kept,waited,secret,key,session in itertools.product(('ambe2','ralcwi'),(False,True),(False,True),(0,1,2),(0,123),(None,0,7)):
        header=bytearray(52);header[48]=secret
        recording=SimpleNamespace(voice_codec=codec,kept=kept,key_waited=waited,header=header,
                                  decryption_key=key,secret_session_id=session)
        assert module.repair_route(recording)==module.reference_route(recording)
    assert module.repair_route(SimpleNamespace(voice_codec='ralcwi'))==0
    with patch.object(module,'library',lambda:None):assert module.repair_route(recording)==module.reference_route(recording)
    log=[];worker=recordings.RecordingWorker.__new__(recordings.RecordingWorker)
    recording=SimpleNamespace(voice_codec='ambe2',kept=True,key_waited=True,header=bytearray(52),
        decryption_key=0,secret_session_id=7,close=lambda **kw:log.append('close'))
    recording.header[48]=2
    def end(saved,keep):log.append('radio');recording.decryption_key=123
    recording.radio=(SimpleNamespace(end=end),object())
    worker.repairs=SimpleNamespace(submit=lambda r:log.append('repair'))
    worker._close_recording(3,recording)
    assert log==['close','radio','repair']


def test_publish_and_large_backup_exact():
    with tempfile.TemporaryDirectory() as folder:
        paths=files(Path(folder));old=bytes(range(256))*10000;paths[0].write_bytes(old)
        temporary=set(paths[2:]);assert module.publish_repair(*paths,temporary)
        assert paths[0].read_bytes()==b'new WAV' and paths[1].read_bytes()==b'new EDU'
        assert paths[4].read_bytes()==old and not paths[2].exists() and not paths[3].exists()


def test_actual_edu_lock_rolls_back_and_wav_lock_preserves_both():
    for target in (0,1):
        with tempfile.TemporaryDirectory() as folder:
            paths=files(Path(folder));kernel,handle=lock(paths[target]);temporary=set(paths[2:])
            try:
                try:module.publish_repair(*paths,temporary)
                except OSError as exc:assert exc.winerror in (5,32,33)
                else:raise AssertionError('locked destination published')
            finally:kernel.CloseHandle(handle)
            assert paths[0].read_bytes()==b'original WAV' and paths[1].read_bytes()==b'original EDU'
            if target==1:assert not paths[4].exists() and not paths[2].exists()
            else:assert paths[4].read_bytes()==b'original WAV' and paths[2].exists()


def test_rollback_failure_retains_original_backup():
    with tempfile.TemporaryDirectory() as folder:
        paths=files(Path(folder));kernel,handle=lock(paths[1])
        kernel.SetFileAttributesW.argtypes=[ct.c_wchar_p,ct.c_uint32]
        assert kernel.SetFileAttributesW(str(paths[2]),1)
        temporary=set(paths[2:])
        try:
            try:module.publish_repair(*paths,temporary)
            except RuntimeError as exc:assert 'Original WAV retained' in str(exc)
            else:raise AssertionError('rollback failure ignored')
            assert paths[4] not in temporary and paths[4].read_bytes()==b'original WAV'
            assert paths[0].read_bytes()==b'new WAV' and paths[1].read_bytes()==b'original EDU'
        finally:
            kernel.CloseHandle(handle)
            for path in paths:
                if path.exists():kernel.SetFileAttributesW(str(path),128)


def test_same_file_backup_rejected_before_truncation_and_old_dll():
    with tempfile.TemporaryDirectory() as folder:
        paths=files(Path(folder));paths[4].unlink();os.link(paths[0],paths[4])
        try:module.publish_repair(*paths,set(paths[2:]))
        except OSError as exc:assert exc.winerror==87
        else:raise AssertionError('aliased backup truncated source')
        assert paths[0].read_bytes()==b'original WAV' and paths[1].read_bytes()==b'original EDU'
        for dll in (None,object()):
            with patch.object(module,'library',lambda:dll):assert module.publish_repair(*paths,set(paths[2:])) is False


def test_copy_or_first_publish_failure_never_changes_originals():
    for index in (2,4):
        with tempfile.TemporaryDirectory() as folder:
            paths=files(Path(folder));paths[index].unlink()
            try:module.publish_repair(*paths,set(paths[2:]))
            except OSError as exc:assert exc.winerror==2
            else:raise AssertionError('missing stage/backup accepted')
            assert paths[0].read_bytes()==b'original WAV' and paths[1].read_bytes()==b'original EDU'
            assert paths[3].read_bytes()==b'new EDU'


if __name__=='__main__':
    test_route_cartesian_and_close_radio_order()
    test_publish_and_large_backup_exact()
    test_actual_edu_lock_rolls_back_and_wav_lock_preserves_both()
    test_rollback_failure_retains_original_backup()
    test_same_file_backup_rejected_before_truncation_and_old_dll()
    test_copy_or_first_publish_failure_never_changes_originals()
    print('repair routes, real share locks, rollback/retained backup and aliased backup: passed')
