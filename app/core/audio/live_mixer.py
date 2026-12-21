# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native live PCM mixing behind the existing output worker."""
import ctypes as ct
import math
import numpy as np
from core.audio.listening_dsp import library


def mix_chunks(chunks, gain, weights=None):
    dll=library()
    if dll is None or not hasattr(dll,"listening_dsp_mix"):
        return None
    if not isinstance(chunks,(list,tuple)) or (weights is not None and not isinstance(weights,(list,tuple))):
        return None
    weights=[1.]*len(chunks) if weights is None else weights
    # Bound coefficients to prevent intermediate float32 overflow. Nonstandard
    # NumPy scalar promotion, nonfinite values and other inputs use the reference.
    def supported(value):
        return type(value) in (int,float,bool) and abs(value)<=1e6 and math.isfinite(value)
    if not supported(gain):return None
    valid=[]
    for chunk,weight in zip(chunks,weights):
        if not chunk:continue
        if type(chunk) is not bytes or not supported(weight):return None
        valid.append((chunk[:len(chunk)-len(chunk)%2],weight))
    if not valid:return b""
    count=len(valid)
    if count>4096:return None
    owners=[ct.c_char_p(chunk) for chunk,_ in valid]
    sources=(ct.c_void_p*count)(*[ct.cast(owner,ct.c_void_p).value for owner in owners])
    lengths=(ct.c_uint64*count)(*[len(chunk)//2 for chunk,_ in valid])
    coefficients=(ct.c_float*count)(*[weight for _,weight in valid])
    output=np.empty(max(lengths),np.int16)
    scratch=np.empty(len(output),np.float32)
    if dll.listening_dsp_mix(sources,lengths,coefficients,count,gain,scratch.ctypes.data,output.ctypes.data,len(output)):
        return None
    return output.tobytes()
