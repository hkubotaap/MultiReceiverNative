# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""PCM transfer parity, buffer ownership and legacy conversion fallback."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from core.audio import metadata_json,repair_loop
from test_repair_loop_native import execute
from test_repair_output_native import make_recording


def test_pcm16_fast_copy_is_exact_frozen_and_releases_exports():
    module=metadata_json.library()
    rng=np.random.default_rng(1632)
    pcm=rng.integers(-32768,32768,640,dtype=np.int16)
    expected=pcm.astype("<i2").tobytes()
    result=module.repair_pcm_bytes(pcm,np.ndarray)
    assert result==expected and type(result) is bytes
    pcm[:]=0
    assert result==expected
    pcm.flags.writeable=False
    before=sys.getrefcount(pcm)
    for _ in range(10000):assert len(module.repair_pcm_bytes(pcm,np.ndarray))==1280
    assert sys.getrefcount(pcm)==before


def cases():
    base=np.arange(1280,dtype=np.int16)
    class Custom(np.ndarray):
        def astype(self,*args,**kwargs):
            return np.full(640,42,dtype=np.int16)
    return [base[:640],base[::2],base[:640][::-1],base[:640].astype(">i2"),
            base[:640].astype(np.float32)/3,base[:640].astype(np.uint16),
            base[:640].reshape(640,1),base[:640].view(Custom)]


def test_unsupported_formats_layouts_and_subclasses_request_reference():
    module=metadata_json.library()
    for pcm in cases()[1:]:
        assert module.repair_pcm_bytes(pcm,np.ndarray) is NotImplemented
    for pcm in [np.zeros(639,dtype=np.int16),[0]*640,bytes(1280),memoryview(np.zeros(640,dtype=np.int16))]:
        assert module.repair_pcm_bytes(pcm,np.ndarray) is NotImplemented


def test_fast_and_reference_conversions_have_identical_loop_effects():
    for pcm in cases():
        before=pcm.tobytes()
        with patch.object(np,"arange",return_value=pcm):
            expected=execute(False)
            actual=execute(True)
        assert actual==expected,(pcm.dtype,pcm.shape,pcm.strides)
        assert pcm.tobytes()==before


def legacy_run(source,raw,metadata,output,job,decoder,key,settings,packet):
    module=metadata_json.library()
    return module.repair_loop(source,raw,metadata,output,job,decoder,key,settings,packet,metadata_json.loads,metadata_json.dumps)


def test_real_default_and_koeori_pcm_bytes_match_legacy_c_loop():
    from core.audio.recording_repair import repair_key_waiting_wav
    native=repair_loop.run
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            result=[]
            for fast in (False,True):
                root=Path(folder)/(engine+str(fast));root.mkdir();paths=make_recording(root)
                with patch.object(repair_loop,"run",native if fast else legacy_run):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert not list(root.glob("*.tmp"))
                result.append(tuple(p.read_bytes() for p in paths))
            assert result[0]==result[1]


if __name__=="__main__":
    test_pcm16_fast_copy_is_exact_frozen_and_releases_exports()
    test_unsupported_formats_layouts_and_subclasses_request_reference()
    test_fast_and_reference_conversions_have_identical_loop_effects()
    test_real_default_and_koeori_pcm_bytes_match_legacy_c_loop()
    print("native PCM bridge: exact/frozen bytes, released buffers, layout/subclass fallback and real repair passed")
