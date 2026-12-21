import ctypes as ct
import math
from unittest.mock import patch
import numpy as np
from core.audio import live_mixer


def reference(chunks,gain,weights=None):
    weights=[1.]*len(chunks) if weights is None else weights
    valid=[(c[:len(c)-len(c)%2],w) for c,w in zip(chunks,weights) if c]
    if not valid:return b''
    result=np.zeros(max(len(c) for c,w in valid)//2,np.float32)
    for c,w in valid:
        x=np.frombuffer(c,np.int16).astype(np.float32)
        result[:len(x)]+=x*w
    audible=sum(w>0 for c,w in valid)
    if audible>1:result/=math.sqrt(audible)
    result*=gain
    np.clip(result,-32768,32767,out=result)
    return result.astype(np.int16).tobytes()


def test_mix_pcm_exact():
    rng=np.random.default_rng(1206)
    for i in range(1200):
        channels=int(rng.choice([0,1,2,3,5,10,30]))
        chunks=[rng.integers(-32768,32768,int(rng.choice([0,1,39,160,640])),dtype=np.int16).tobytes()
                +(b'x' if i%11==0 else b'') for _ in range(channels)]
        weights=[float(rng.choice([0.,.01,.25,.7,1.,2.,-1.])) for _ in chunks]
        gain=float(rng.choice([0.,.01,.3,1.,1.3,2.,10.,-1.]))
        actual=live_mixer.mix_chunks(chunks,gain,weights)
        assert actual is not None
        assert actual==reference(chunks,gain,weights),i
    assert live_mixer.mix_chunks([b'x'],1.)==b''
    assert live_mixer.mix_chunks([bytes(8)],1.,[])==b''


def test_special_input_fallback():
    assert live_mixer.mix_chunks([bytes(4)],np.float64(1.)) is None
    assert live_mixer.mix_chunks([bytes(4)],float('inf')) is None
    assert live_mixer.mix_chunks([bytes(4)],1.,[float('nan')]) is None
    with patch.object(live_mixer,'library',return_value=None):
        assert live_mixer.mix_chunks([bytes(4)],1.) is None


def test_invalid_capacity_keeps_buffers():
    source=np.ones(8,np.int16)
    inputs=(ct.c_void_p*1)(source.ctypes.data)
    lengths=(ct.c_uint64*1)(8)
    weights=(ct.c_float*1)(1.)
    scratch=np.full(8,99,np.float32)
    output=np.full(8,-99,np.int16)
    assert live_mixer.library().listening_dsp_mix(inputs,lengths,weights,1,1.,
        scratch.ctypes.data,output.ctypes.data,7)==-1
    np.testing.assert_array_equal(scratch,np.full(8,99,np.float32))
    np.testing.assert_array_equal(output,np.full(8,-99,np.int16))


if __name__=='__main__':
    test_mix_pcm_exact()
    test_special_input_fallback()
    test_invalid_capacity_keeps_buffers()
    print('1200 variable-length mixes up to 30 channels: exact; normal exit')
