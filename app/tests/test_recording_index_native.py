# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import ctypes as ct
import json
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch
import numpy as np
from core.audio import recording_index_native as native
import recording_index


def test_index_exact_bytes_load_and_versions():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);a=recording_index.RecordingIndex(str(root/'\u7d22\u5f15.json'))
        with patch.object(recording_index,'native_load_index',return_value=(False,None)):
            b=recording_index.RecordingIndex(str(root/'reference.json'))
        for i in range(1200):
            base=f'20261012_120000_{i:06d}_ch03'
            for index in (a,b):
                index.put_header(base,(i,1700000000123456700+i*100),(351200000,'\u53d7\u4fe1\U0001f600',True))
        assert a.save()
        with patch.object(recording_index,'native_save_index',return_value=None):assert b.save()
        assert Path(a.path).read_bytes()==Path(b.path).read_bytes()
        reloaded=recording_index.RecordingIndex(a.path)
        assert reloaded._headers==a._headers and not reloaded._dirty
        assert not a.save()
        keep=set(list(a._headers)[:10]);assert a.save(keep)
        assert set(recording_index.RecordingIndex(a.path)._headers)==keep
        for version in (1,2,3,4,5):
            data={'version':version,'records':{'20261012_x':{'r':[1,2,351200000,'CSM',True]}}}
            assert native.save_index(a.path,data)
            loaded=recording_index.RecordingIndex(a.path)
            assert loaded.header('20261012_x',(1,2))==(351200000,'CSM',True)
            assert loaded._dirty==(version!=5)
        for content in (b'',b'not json',b'\xef\xbb\xbf{}',b'\xff'):
            Path(a.path).write_bytes(content)
            assert recording_index.RecordingIndex(a.path)._headers=={}


def test_failed_replace_keeps_old_index_and_dirty():
    kernel=ct.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.argtypes=[ct.c_wchar_p,ct.c_uint32,ct.c_uint32,ct.c_void_p,ct.c_uint32,ct.c_uint32,ct.c_void_p]
    kernel.CreateFileW.restype=ct.c_void_p
    kernel.CloseHandle.argtypes=[ct.c_void_p];kernel.CloseHandle.restype=ct.c_int
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'index.json';index=recording_index.RecordingIndex(str(path))
        index.put_header('one',(1,2),(3,'old',False));assert index.save();old=path.read_bytes()
        index.put_header('two',(4,5),(6,'new',True))
        handle=kernel.CreateFileW(str(path),0x80000000,3,None,3,0,None)
        assert handle not in (None,ct.c_void_p(-1).value)
        try:
            assert not index.save() and index._dirty and path.read_bytes()==old
            assert Path(str(path)+'.tmp').exists()
        finally:kernel.CloseHandle(handle)
        assert index.save() and not index._dirty and set(json.loads(path.read_text())['records'])=={'one','two'}
        index.put_header('three',(7,8),(9,'third',False));old=path.read_bytes()
        temporary=Path(str(path)+'.tmp');temporary.mkdir()
        assert not index.save() and index._dirty and path.read_bytes()==old
        temporary.rmdir();assert index.save()


def test_update_during_save_is_not_lost():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'index.json';index=recording_index.RecordingIndex(str(path))
        index.put_header('one',(1,2),(3,'first',False))
        dll=native.library();entered,release=threading.Event(),threading.Event()
        class Proxy:
            def __getattr__(self,name):return getattr(dll,name)
            def listening_dsp_index_save(self,*args):
                entered.set();assert release.wait(3.)
                return dll.listening_dsp_index_save(*args)
        results=[]
        # The save is paused while writing, on whichever writer is in use (C settings store or this DLL).
        save=recording_index.settings_files.save
        def paused_save(*args,**kwargs):
            entered.set();assert release.wait(3.)
            return save(*args,**kwargs)
        with patch.object(native,'library',return_value=Proxy()),patch.object(recording_index.settings_files,'save',paused_save):
            thread=threading.Thread(target=lambda:results.append(index.save()));thread.start()
            try:
                assert entered.wait(2.)
                index.put_header('two',(4,5),(6,'second',True))
            finally:release.set();thread.join(timeout=3.)
        assert results==[True] and index._dirty
        assert set(json.loads(path.read_text())['records'])=={'one'}
        assert index.save() and set(json.loads(path.read_text())['records'])=={'one','two'}


def test_cache_decisions_folder_stamp_and_fallback():
    rng=np.random.default_rng(91)
    values=(-2**63,-1,0,1,10**12,2**63-1)
    for i in range(6000):
        now,stamp,settle=[int(values[int(rng.integers(len(values)))]) for _ in range(3)]
        cached=None if i%3==0 else (stamp if i%2 else -1,[])
        age=now-stamp
        expected=cached is not None and cached[0]==stamp and age>0 and age>settle
        assert native.reusable(now,stamp,settle,cached)==expected
    assert native.reusable(0,0,float('inf'),None) is None
    assert native.reusable(2**100,0,0,(0,[])) is None
    with tempfile.TemporaryDirectory() as folder:
        assert native.folder_stamp(folder)==(os.stat(folder).st_mtime_ns,0)
        assert native.folder_stamp(Path(folder)/'none')[1]
        with patch.object(native,'library',return_value=None):
            assert native.load_index(str(Path(folder)/'none'))==(False,None)
            assert native.save_index(str(Path(folder)/'none'),{}) is None
            assert native.folder_stamp(folder) is None


def test_opt_in_cache_matches_default():
    from recording_scan import DirScanCache
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder);(path/'one.t98raw').write_bytes(b'abc')
        old=__import__('time').time()-10800;os.utime(path,(old,old))
        reference=DirScanCache();candidate=DirScanCache(native_cache=True)
        for _ in range(3):
            assert candidate.day_files(str(path),'.t98raw')==reference.day_files(str(path),'.t98raw')
            assert (candidate.scanned,candidate.reused)==(reference.scanned,reference.reused)
        (path/'two.t98raw').write_bytes(b'def')
        assert candidate.day_files(str(path),'.t98raw')==reference.day_files(str(path),'.t98raw')


if __name__=='__main__':
    test_index_exact_bytes_load_and_versions()
    test_failed_replace_keeps_old_index_and_dirty()
    test_update_during_save_is_not_lost()
    test_cache_decisions_folder_stamp_and_fallback()
    test_opt_in_cache_matches_default()
    print('index bytes/migrations, locked replace, concurrent update, 6000 cache cases: exact; normal exit')
