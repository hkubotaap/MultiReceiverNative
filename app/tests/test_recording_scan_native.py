# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from core.audio import recording_scan_native as native
import recording_scan


def reference(path,ext):
    out=[]
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False) and entry.name.endswith(ext):
                    st=entry.stat();out.append((entry.name,st.st_size,st.st_mtime_ns))
    except OSError:pass
    return out


def make_tree(root):
    for i in range(1000):
        name=('音声_😀_' if i%2 else 'raw_')+str(i).zfill(5)+('.t98raw' if i%3 else '.T98RAW')
        path=root/name;path.write_bytes(bytes([i%256])*(i%512))
        os.utime(path,ns=(1700000000123456700+i*100,1700000000123456700+i*100))
    (root/'sub.t98raw').mkdir();(root/'else').mkdir()
    (root/'zero.t98raw').write_bytes(b'');os.utime(root/'zero.t98raw',ns=(0,0))


def test_native_snapshot_matches_order_size_and_ns():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);make_tree(root)
        for ext in ('.t98raw','.T98RAW','','.missing'):
            rows,error=native.directory(root,ext)
            assert error==0
            expected=reference(root,ext)
            assert [(name,size,mtime) for name,size,mtime,isdir in rows if not isdir]==expected
            assert recording_scan.files_in_dir(root,ext)==expected
        cache=recording_scan.DirScanCache()
        files,subdirs=cache._files_in(root,'.t98raw')
        assert files==reference(root,'.t98raw')
        with os.scandir(root) as rows:
            expected_subdirs=[entry.path for entry in rows if entry.is_dir(follow_symlinks=False)]
        assert subdirs==expected_subdirs
        expected=reference(root,'.t98raw')
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:recording_scan.files_in_dir(root,'.t98raw'),range(24)))
        assert all(rows==expected for rows in results)


def test_missing_empty_growth_and_special_fallback():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        assert recording_scan.files_in_dir(root/'.missing','.t98raw')==[]
        assert native.directory(root,'.t98raw')==([],0)
        path=root/'one.t98raw';path.write_bytes(b'a')
        assert recording_scan.files_in_dir(root,'.t98raw')==reference(root,'.t98raw')
        with path.open('ab') as file:file.write(b'b'*99)
        assert recording_scan.files_in_dir(root,'.t98raw')==reference(root,'.t98raw')
        assert recording_scan.files_in_dir(root,('.t98raw','.jsonl'))==reference(root,('.t98raw','.jsonl'))
        assert native.directory(str(root)+'\0','') is None
        assert native.directory(root,'\0') is None
        with patch.object(native,'library',return_value=None):
            assert recording_scan.files_in_dir(root,'.t98raw')==reference(root,'.t98raw')
        link=root/'link.t98raw'
        try:os.symlink(path,link)
        except OSError:pass
        else:
            assert native.directory(root,'.t98raw') is None
            assert recording_scan.files_in_dir(root,'.t98raw')==reference(root,'.t98raw')


if __name__=='__main__':
    test_native_snapshot_matches_order_size_and_ns()
    test_missing_empty_growth_and_special_fallback()
    print('1001 files, Unicode/order/ns metadata, concurrent snapshots, growth and fallback: exact; normal exit')
