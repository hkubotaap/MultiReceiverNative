# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import threading
import time
import numpy as np
from core.audio import recording_lifecycle as lifecycle


def fixture(root):
    pending=root/'保留';pending.mkdir()
    final=root/'公開';final.mkdir()
    sources=tuple(pending/name for name in ('raw.bin','edu.jsonl','音声.wav'))
    targets=tuple(final/p.name for p in sources)
    for i,path in enumerate(sources):path.write_bytes(bytes([i+1])*20)
    return SimpleNamespace(path=sources[0],edu_path=sources[1],wav_path=sources[2],
        final_paths=targets,pending_dir=pending,_created_paths=list(sources))


def test_keep_thresholds_and_arbitrary_integers():
    assert hasattr(lifecycle.library(),'listening_dsp_record_keep')
    rng=np.random.default_rng(84)
    for i in range(5000):
        frames=int(rng.integers(10000)) if i%5 else 2**100
        r=SimpleNamespace(samples_written=int(rng.integers(100000)),minimum_samples=int(rng.integers(100000)),
            frames=frames,crc_ok_frames=frames if i%5==0 else int(rng.integers(10000)),min_crc_percent=int(rng.integers(101)))
        discard=bool(rng.integers(2))
        low=r.min_crc_percent and r.crc_ok_frames*100<r.min_crc_percent*r.frames
        assert lifecycle.keep_recording(r,discard)==(not(discard or r.samples_written<r.minimum_samples or low))
    keep=ct.c_int32(99)
    assert lifecycle.library().listening_dsp_record_keep(0,0,2**64-1,2**64-1,100,False,ct.byref(keep))==-1
    assert keep.value==99


def test_publish_collision_partial_and_owned_deletion():
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder));payload=[p.read_bytes() for p in r._created_paths]
        assert lifecycle.finalize_recording(r,True)
        assert not r.pending_dir.exists() and [p.read_bytes() for p in r.final_paths]==payload
        assert (r.path,r.edu_path,r.wav_path)==r.final_paths
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder));original=r.edu_path;r.final_paths[1].write_bytes(b'existing')
        try:lifecycle.finalize_recording(r,True)
        except FileExistsError as exc:assert Path(exc.filename)==original
        else:raise AssertionError('existing destination replaced')
        assert r.final_paths[0].exists() and not r.path.exists()
        assert r.edu_path.exists() and r.wav_path.exists() and r.final_paths[1].read_bytes()==b'existing'
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder));extra=r.pending_dir/'unrelated';extra.write_bytes(b'keep')
        try:lifecycle.finalize_recording(r,True)
        except OSError:pass
        else:raise AssertionError('nonempty directory removed')
        assert (r.path,r.edu_path,r.wav_path)==r.final_paths and extra.read_bytes()==b'keep'
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder));extra=r.pending_dir/'unrelated';extra.write_bytes(b'keep')
        r._created_paths[0].unlink()
        try:lifecycle.finalize_recording(r,False)
        except OSError:pass
        else:raise AssertionError('nonempty directory removed')
        assert extra.read_bytes()==b'keep' and not any(p.exists() for p in r._created_paths)


def test_real_sharing_retry_and_exhaustion():
    kernel=ct.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.argtypes=[ct.c_wchar_p,ct.c_uint32,ct.c_uint32,ct.c_void_p,ct.c_uint32,ct.c_uint32,ct.c_void_p]
    kernel.CreateFileW.restype=ct.c_void_p
    kernel.CloseHandle.argtypes=[ct.c_void_p];kernel.CloseHandle.restype=ct.c_int
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder));handle=kernel.CreateFileW(str(r.path),0x80000000,0,None,3,0,None)
        assert handle not in (None,ct.c_void_p(-1).value)
        released=threading.Event()
        def release():
            time.sleep(.15);kernel.CloseHandle(handle);released.set()
        thread=threading.Thread(target=release);thread.start()
        try:assert lifecycle.finalize_recording(r,True)
        finally:thread.join(timeout=2.)
        assert released.is_set() and r.path.exists() and not r.pending_dir.exists()
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder));handle=kernel.CreateFileW(str(r.path),0x80000000,0,None,3,0,None)
        assert handle not in (None,ct.c_void_p(-1).value)
        try:
            src=(ct.c_wchar_p*1)(str(r.path));dst=(ct.c_wchar_p*1)(str(r.final_paths[0]));completed=ct.c_uint32(99)
            error=lifecycle.library().listening_dsp_record_finalize(src,dst,1,True,None,2,5,ct.byref(completed))
            assert error in (5,32,33) and completed.value==0
            assert r.path.exists() and not r.final_paths[0].exists()
        finally:kernel.CloseHandle(handle)


def test_old_dll_fallback():
    with tempfile.TemporaryDirectory() as folder:
        r=fixture(Path(folder))
        with patch.object(lifecycle,'library',return_value=None):assert lifecycle.finalize_recording(r,True) is False
        assert all(p.exists() for p in r._created_paths)


if __name__=='__main__':
    test_keep_thresholds_and_arbitrary_integers()
    test_publish_collision_partial_and_owned_deletion()
    test_real_sharing_retry_and_exhaustion()
    test_old_dll_fallback()
    print('5000 retention decisions, publish/collision/partial progress, real lock retry, owned deletion: passed')
