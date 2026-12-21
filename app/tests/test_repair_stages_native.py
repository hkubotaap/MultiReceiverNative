# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native stage lifetime and retained backup behavior."""
from pathlib import Path
import tempfile
from unittest.mock import patch
from core.audio import repair_stages as target
from core.audio import repair_publish
from test_repair_output_native import make_recording
from test_repair_publish_native import lock


def test_native_creation_cleanup_and_no_reference_replay():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);missing=root/"missing"/"file.wav"
        with patch.object(target.tempfile,"NamedTemporaryFile",side_effect=AssertionError("reference stage on native path")):
            with target.StageFiles() as pool:
                assert pool.handle
                paths=[pool.stage(root/"voice.wav") for _ in range(20)]
                assert len(set(paths))==20 and all(p.exists() and p.suffix==".tmp" and p.parent==root for p in paths)
                try:pool.stage(missing)
                except OSError:pass
                else:raise AssertionError("missing directory accepted")
                pool.discard(root/"unowned")
            assert not list(root.iterdir())
            pool.close()
            try:pool.stage(root/"closed")
            except ValueError:pass
            else:raise AssertionError("closed pool accepted")


def test_retention_and_body_error_cleanup_old_and_native():
    dll=target.library()
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        for backend in (dll,None,object()):
            with patch.object(target,"library",return_value=backend):
                try:
                    with target.StageFiles() as pool:
                        keep=pool.stage(root/"keep.wav");keep.write_bytes(b"backup")
                        other=pool.stage(root/"other.wav");pool.discard(keep)
                        raise RuntimeError("body failure")
                except RuntimeError as exc:assert str(exc)=="body failure"
                assert keep.read_bytes()==b"backup" and not other.exists()
                keep.unlink()


def test_real_rollback_failure_keeps_original_after_pool_cleanup():
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);wav=root/"voice.wav";edu=root/"voice.jsonl"
        wav.write_bytes(b"original WAV");edu.write_bytes(b"original EDU")
        kernel,handle=lock(edu)
        import ctypes as ct
        kernel.SetFileAttributesW.argtypes=[ct.c_wchar_p,ct.c_uint32]
        try:
            with target.StageFiles() as pool:
                ws,es,backup=[pool.stage(path) for path in (wav,edu,wav)]
                ws.write_bytes(b"new WAV");es.write_bytes(b"new EDU")
                assert kernel.SetFileAttributesW(str(ws),1)
                try:repair_publish.publish_repair(wav,edu,ws,es,backup,pool)
                except RuntimeError as exc:assert str(backup) in str(exc)
                else:raise AssertionError("rollback failure ignored")
            assert backup.read_bytes()==b"original WAV"
            assert wav.read_bytes()==b"new WAV" and edu.read_bytes()==b"original EDU"
            assert not ws.exists() and not es.exists()
        finally:
            kernel.CloseHandle(handle)
            for path in root.iterdir():kernel.SetFileAttributesW(str(path),128)


def test_real_default_and_koeori_pool_paths_match():
    from core.audio.recording_repair import repair_key_waiting_wav
    dll=target.library()
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            result=[]
            for native in (False,True):
                root=Path(folder)/(engine+str(native));root.mkdir();paths=make_recording(root)
                with patch.object(target,"library",return_value=dll if native else None):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert not list(root.glob("*.tmp"))
                result.append(tuple(p.read_bytes() for p in paths))
            assert result[0]==result[1]


def test_long_directory_reference_selection_can_share_native_pool():
    original=target.tempfile.NamedTemporaryFile
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        for keep in (False,True):
            long=root/("a"*250)/"voice.wav"
            def reference(**kwargs):
                assert kwargs["dir"]==long.parent
                return original(dir=root,prefix="fallback.",suffix=".tmp",delete=False)
            with target.StageFiles() as pool:
                assert pool.handle
                native=pool.stage(root/"native.wav")
                with patch.object(target.tempfile,"NamedTemporaryFile",side_effect=reference) as fallback:
                    legacy=pool.stage(long)
                    fallback.assert_called_once()
                if keep:pool.discard(legacy)
            assert not native.exists() and legacy.exists()==keep
            if keep:legacy.unlink()


if __name__=="__main__":
    test_native_creation_cleanup_and_no_reference_replay()
    test_retention_and_body_error_cleanup_old_and_native()
    test_real_rollback_failure_keeps_original_after_pool_cleanup()
    test_real_default_and_koeori_pool_paths_match()
    test_long_directory_reference_selection_can_share_native_pool()
    print("repair stages: unique creation/cleanup, errors, real rollback retention, old DLL and exact repair passed")
