# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Source snapshot ownership, failure semantics and real repair parity."""
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from core.audio import repair_sources as target
from test_repair_output_native import make_recording


def files(root):
    paths=tuple(root/str(i) for i in range(3))
    for path in paths:path.write_bytes(b"original")
    return paths


def test_native_snapshot_checks_without_python_stamp_objects():
    with tempfile.TemporaryDirectory() as folder:
        paths=files(Path(folder))
        with patch.object(target,"source_stamps",side_effect=AssertionError("Python snapshot fallback")):
            with target.SourceSnapshot(paths) as snapshot:
                assert snapshot.handle
                snapshot.check()
                with paths[1].open("ab") as source:source.write(b"changed")
                try:snapshot.check()
                except ValueError as exc:assert str(exc)=="Recording changed during key restoration"
                else:raise AssertionError("modified source accepted")
            assert snapshot.closed and snapshot.handle is None and snapshot._values is None
            snapshot.close()
            try:snapshot.check()
            except ValueError as exc:assert "closed" in str(exc)
            else:raise AssertionError("closed snapshot accepted")


def test_same_metadata_semantics_and_missing_file_exception_order():
    with tempfile.TemporaryDirectory() as folder:
        paths=files(Path(folder))
        os.utime(paths[0],ns=(0,-1000000000))
        with target.SourceSnapshot(paths) as snapshot:
            stamp=paths[0].stat().st_mtime_ns
            paths[0].write_bytes(b"modified")
            os.utime(paths[0],ns=(0,stamp))
            snapshot.check()  # Existing size+mtime contract, not a content hash.
            paths[1].unlink();paths[2].unlink()
            try:snapshot.check()
            except FileNotFoundError as exc:assert exc.filename==str(paths[1])
            else:raise AssertionError("missing source accepted")
        try:target.SourceSnapshot(paths)
        except FileNotFoundError as exc:assert exc.filename==str(paths[1])
        else:raise AssertionError("missing source accepted at setup")


def test_old_dll_and_exception_cleanup():
    with tempfile.TemporaryDirectory() as folder:
        paths=files(Path(folder))
        for old in (None,object()):
            with patch.object(target,"library",return_value=old):
                with target.SourceSnapshot(paths) as snapshot:
                    assert snapshot.handle is None
                    snapshot.check()
        dll=target.library()
        class Transient:
            def listening_dsp_repair_snapshot_check(self,*args):return -1
            def __getattr__(self,name):return getattr(dll,name)
        with patch.object(target,"library",return_value=Transient()):
            with target.SourceSnapshot(paths) as transient:
                transient.check()  # Read-only error retry compares the original native evidence.
        snapshot=None
        try:
            with target.SourceSnapshot(paths) as snapshot:raise RuntimeError("body failure")
        except RuntimeError:pass
        assert snapshot.closed and snapshot.handle is None


def test_real_default_and_koeori_snapshot_path_match():
    from core.audio.recording_repair import repair_key_waiting_wav
    dll=target.library()
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            outputs=[]
            for native in (False,True):
                root=Path(folder)/(engine+str(native));root.mkdir();paths=make_recording(root)
                class Older:
                    def __getattr__(self,name):
                        if "repair_snapshot" in name:raise AttributeError(name)
                        return getattr(dll,name)
                with patch.object(target,"library",return_value=dll if native else Older()):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert not list(root.glob("*.tmp"))
                outputs.append(tuple(p.read_bytes() for p in paths))
            assert outputs[0]==outputs[1],engine


def test_setup_abort_and_no_wait_release_snapshot_without_publication():
    import wave
    from core.audio.recording_repair import repair_key_waiting_wav
    original=target.SourceSnapshot
    released=[]
    class Observed(original):
        def close(self):
            if getattr(self,"handle",None):released.append(True)
            super().close()
    with tempfile.TemporaryDirectory() as folder:
        for invalid in (False,True):
            root=Path(folder)/str(invalid);root.mkdir();paths=make_recording(root,waiting=False)
            if invalid:paths[2].write_bytes(b"invalid WAV")
            before=[p.read_bytes() for p in paths];released.clear()
            with patch.object(target,"SourceSnapshot",Observed):
                if invalid:
                    try:repair_key_waiting_wav(*paths,12345,{"speaker_agc":False})
                    except wave.Error:pass
                    else:raise AssertionError("invalid WAV accepted")
                else:
                    assert not repair_key_waiting_wav(*paths,12345,{"speaker_agc":False})
            assert released==[True]
            assert [p.read_bytes() for p in paths]==before and not list(root.glob("*.tmp"))


if __name__=="__main__":
    test_native_snapshot_checks_without_python_stamp_objects()
    test_same_metadata_semantics_and_missing_file_exception_order()
    test_old_dll_and_exception_cleanup()
    test_real_default_and_koeori_snapshot_path_match()
    test_setup_abort_and_no_wait_release_snapshot_without_publication()
    print("source snapshots: C ownership/change checks, missing files, cleanup and default/Koeori bytes passed")
