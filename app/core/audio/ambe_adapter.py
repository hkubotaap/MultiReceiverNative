# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""AMBE 3600x2450 FEC/bit helpers, backed by the independent AMBE+2 decoder.

mbelib is no longer used. The Golay(24,12)/Golay(23,12)+PN de-FEC and the ThumbDV
(2450) bit ordering come from the bundled ``ambe2`` package (core.audio.independent_ambe),
verified bit-identical to the old mbelib path on random blocks.

The per-block FEC report runs in C (native_ui/src/receive_core_py.c via core.native_receive): the
codec DLL's own ambe2_fec plus the T49 bit order, instead of per-bit Python lists. The Python below
is the reference, used without the library or for input it does not take (not 9 bytes of bytes).
"""
import ctypes
from dataclasses import dataclass
import importlib

from core import native_receive
from core.audio.independent_ambe import _load as _ambe2_module, load_error


@dataclass(frozen=True)
class FecResult:
    payload: bytes        # 7-byte AMBE2450 (ThumbDV / T49 order)
    c0_errors: int
    total_errors: int

    @property
    def bad(self):
        return self.c0_errors >= 4 or (self.c0_errors >= 2 and self.total_errors >= 6)


def _bitio():
    module = _ambe2_module()
    if module is None:
        raise ImportError(load_error() or "independent AMBE+2 decoder not available")
    return module.bitio


def bits_to_bytes(bits):
    result = []
    for index in range(0, len(bits), 8):
        byte_val = 0
        chunk_len = min(8, len(bits) - index)
        for bit_offset in range(chunk_len):
            byte_val = (byte_val << 1) | bits[index + bit_offset]
        if chunk_len < 8:
            byte_val <<= 8 - chunk_len
        result.append(byte_val)
    return result


def fec_demod_to_2450_payload(payload_3600: bytes) -> bytes:
    """9-byte 3600 block (DIBIT36 order) -> 7-byte 2450 parameters (ThumbDV order)."""
    try:
        bitio = _bitio()
        u = bitio.fec_decode(bitio.dibit36_to_c(bytes(payload_3600))).u
        return bitio.info49_to_t49(bitio.u_to_info49(u))
    except Exception:
        return b"\x00" * 7


_native_fec = None   # the bound receive core, False when it cannot be used


def _fec_library():
    """The receive core bound to the decoder DLL's ambe2_fec, or None."""
    global _native_fec
    if _native_fec is None:
        _native_fec = False
        library, module = native_receive.library(), _ambe2_module()
        if library is not None and module is not None and hasattr(library, "fec_setup"):
            try:
                fast = importlib.import_module(module.__name__ + ".fast")
                dll = fast._load(phase=True) or fast._load(phase=False)
                if dll is not None:
                    address = ctypes.cast(dll.ambe2_fec, ctypes.c_void_p).value
                    library.fec_setup(address, fast.FORMAT_CODES["DIBIT36"], tuple(module.bitio.T49_Q), FecResult)
                    if hasattr(library, "soft_setup"):   # the soft-codeword check uses the same de-interleave
                        library.soft_setup([cell for pair in module.bitio.T.INTERLEAVE for cell in pair])
                    _native_fec = library
            except (ImportError, AttributeError, OSError, ValueError):
                _native_fec = False
    return _native_fec or None


def fec_demod_blocks(payloads):
    """[fec_demod_with_errors(p) for p in payloads] (one C call for the usual 9-byte blocks)."""
    library = _fec_library()
    if library is not None and type(payloads) is list:
        reports = library.fec_reports(payloads)
        if reports is not NotImplemented:
            return reports
    return [fec_demod_with_errors(payload) for payload in payloads]


def fec_demod_with_errors(payload: bytes) -> FecResult:
    """Golay de-FEC of a 9-byte 3600 block: 2450 payload plus the hard-decision
    error distances (c0 = e0, total = e0 + e1) from FEC-HARD-P23-v1."""
    library = _fec_library()
    if library is not None:
        report = library.fec_report(payload)
        if report is not NotImplemented:
            return report
    return _reference_fec_demod_with_errors(payload)


def _reference_fec_demod_with_errors(payload: bytes) -> FecResult:
    if len(payload) != 9:
        raise ValueError("AMBE3600 payload must be 9 bytes.")
    bitio = _bitio()
    res = bitio.fec_decode(bitio.dibit36_to_c(bytes(payload)))
    payload_2450 = bitio.info49_to_t49(bitio.u_to_info49(res.u))
    return FecResult(payload_2450, res.e0, res.e0 + res.e1)


def payloads_3600_to_2450(payloads_3600):
    return [fec_demod_to_2450_payload(payload) for payload in payloads_3600]
