# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The independent AMBE+2 voice decoder: the only codec for STD-T98 voice.

The decoder is bundled at app/vendor/ambe2 (built from AMBE2_DECODER_SPEC.md,
profile HR-PUBLIC-ALLFRAMES-v1). STD_T98_AMBE2_PATH overrides the location;
D:\\ai\\ambe\\impl is a development fallback. If the codec cannot be imported,
VoicePlayback reports "Decoder unavailable" and preserves timing with silence.

Playback uses regenerated-phase C synthesis with high-band shelf by default, including Multi
Receiver live audio, secret-call replay, WAV recording and offline listening.
If unavailable, it falls back to reference C, then Python. Set
STD_T98_AMBE2_BACKEND=c (or reference) for reference C, or python for Python.

The codec keeps its own repeat/mute state across frames, so it must
see every 20 ms of the call in order: lost bursts go in as MISSING_20MS events
before the burst that follows them. Channel quality is always the codec's own hard
FEC distance of the received 72-bit block (spec §4.1.1), never mbelib's counts.
"""
import importlib
import os
import sys

import numpy as np

# The decoder is bundled at app/vendor/ambe2 (synced from its reference source by
# D:\ai\ambe\impl\tools\sync_to_app.py). The app imports that copy, so it is
# self-contained. STD_T98_AMBE2_PATH overrides the location (e.g. to the reference
# source for development).
_APP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLED_PATH = os.path.join(_APP, "vendor")
_module = None
_load_error = None


def _load():
    global _module, _load_error
    if _module is None and _load_error is None:
        override = os.environ.get("STD_T98_AMBE2_PATH")
        # Override (e.g. the reference source for development), else the bundled copy.
        paths = [override] if override else [BUNDLED_PATH]
        for path in reversed(paths):             # first entry ends up first on sys.path
            if path and path not in sys.path:
                sys.path.insert(0, path)
        try:
            _module = importlib.import_module("ambe2")
        except ImportError as exc:
            _load_error = f"{type(exc).__name__}: {exc}"
    return _module


def available():
    return _load() is not None


def load_error():
    _load()
    return _load_error


def backend():
    """"c" when the C port is used, "python" for the reference, None if unavailable."""
    module = _load()
    if module is None:
        return None
    return "c" if _decoder_class(module).__module__.endswith(".fast") else "python"


def _decoder_class(module):
    selected = os.environ.get("STD_T98_AMBE2_BACKEND", "").strip().lower()
    if selected != "python":
        try:
            fast = importlib.import_module(f"{module.__name__}.fast")
        except (ImportError, OSError):
            return module.Decoder
        # Older development overrides may only contain the reference decoder.
        phase_decoder = getattr(fast, "PhaseDecoder", None)
        if selected not in ("c", "reference") and phase_decoder is not None:
            try:
                if fast.available(phase=True):
                    return phase_decoder
            except (ImportError, OSError, AttributeError):
                pass  # Missing/incompatible phase DLL: still try reference C.
        try:
            if fast.available():
                return fast.Decoder
        except (ImportError, OSError, AttributeError):
            pass
    return module.Decoder


class IndependentAmbe:
    """One call's codec stream. Every method returns (int16[160], action)."""

    def __init__(self, shelf=True):
        module = _load()
        if module is None:
            raise ImportError(_load_error)
        self._mod = module
        self.shelf = bool(shelf)
        cls = _decoder_class(module)
        self.decoder = cls(shelf=True) if self.shelf else cls()
        # The playback API keeps identical PCM/state, skips unused float output
        # and builds detailed metadata only if last_meta is inspected.
        self._decode = getattr(self.decoder, "decode_playback", self.decoder.decode)
        self.input_errors = 0
        self.soft_rejects = 0
        self._last_result = None

    def set_shelf(self, enabled):
        """Switch rendering at a frame boundary, keeping predictor/phase/noise history.

        The last frame's cached amplitudes remain the interpolation endpoint;
        the new setting is applied when the next voice model is reconstructed.
        """
        enabled = bool(enabled)
        if enabled == self.shelf:
            return
        cls = type(self.decoder)
        replacement = cls(shelf=True) if enabled else cls()
        replacement.state = self.decoder.state
        self.decoder = replacement
        self._decode = getattr(replacement, "decode_playback", replacement.decode)
        self.shelf = enabled

    @property
    def last_meta(self):
        """Detailed metadata of the last event, materialized only on demand."""
        return self._last_result.meta if self._last_result is not None else None

    def _accepted(self, result):
        self._last_result = result
        action = result.action if hasattr(result, "action") else result.meta["action"]
        return result.pcm, action

    def _run_strict(self, **kwargs):
        return self._accepted(self._decode(**kwargs))

    def _run(self, **kwargs):
        try:
            r = self._decode(**kwargs)
        except (self._mod.InputInvalid, self._mod.NumericInvalid):
            # The frame is unusable; keep the 20 ms timing as an explicit loss.
            self.input_errors += 1
            r = self._decode(missing=True)
        return self._accepted(r)

    def decode_raw(self, block, soft_block=None):
        """A received 72-bit block (9 bytes, DIBIT36 order as recorded in .t98raw).
        ``soft_block``: the soft-decision codeword of it (protocol service "soft_fec");
        the codec then takes the parameters from it and rates the frame by its
        distance to the received bits (HR-PUBLIC-ALLFRAMES-SOFT-v1)."""
        if soft_block is not None:
            try:
                return self._run_strict(data=bytes(block), fmt="DIBIT36", soft_codeword=bytes(soft_block))
            except self._mod.InputInvalid:
                self.soft_rejects += 1          # not a codeword of this block: use the hard bits
        return self._run(data=bytes(block), fmt="DIBIT36")

    def _quality(self, raw_block, soft_block):
        bitio = self._mod.bitio
        c = bitio.dibit36_to_c(bytes(raw_block))
        if soft_block is not None:
            try:
                return bitio.soft_fec_decode(c, bitio.dibit36_to_c(bytes(soft_block)))
            except self._mod.InputInvalid:
                self.soft_rejects += 1
        return self._mod.fec_decode(c)

    def soft_quality_bad(self, raw_block, soft_block):
        """Validate soft FEC for reception gating without changing decoder counters."""
        from core.audio.ambe_adapter import _fec_library
        library = _fec_library()   # in C (receive_core) for the usual 9-byte blocks
        if library is not None and hasattr(library, "soft_quality_bad"):
            bad = library.soft_quality_bad(raw_block, soft_block)
            if bad is not NotImplemented:
                return bad
        bitio = self._mod.bitio
        try:
            report = bitio.soft_fec_decode(bitio.dibit36_to_c(bytes(raw_block)),
                                          bitio.dibit36_to_c(bytes(soft_block)))
        except self._mod.InputInvalid:
            return None
        return bool(report.failure or report.e0 >= 4 or (report.e0 >= 2 and report.e0 + report.e1 >= 6))

    def decode_info(self, payload_t49, raw_block, soft_block=None):
        """49 parameter bits in ThumbDV (T49) order, e.g. after secret descrambling,
        with the channel quality of the 72-bit block they came from (distance to the
        soft codeword when ``soft_block`` is given)."""
        from core.audio.library_decode import decode_frame
        result = decode_frame(self, raw=raw_block, info=payload_t49, kind=1, soft=soft_block)
        if result is not None:
            return result
        report = self._quality(raw_block, soft_block)
        payload = bytes(payload_t49[:6]) + bytes([payload_t49[6] & 0x80])
        return self._run(data=payload, fmt="T49", quality=(report.e0, report.e1, report.failure))

    def decode_clean(self, payload_t49):
        """49 bits with no channel quality (2450 packets): declared error-free."""
        payload = bytes(payload_t49[:6]) + bytes([payload_t49[6] & 0x80])
        return self._run(data=payload, fmt="T49", declared_clean=True)

    def missing(self, frames20):
        """`frames20` lost 20 ms frames -> PCM (repeat, then comfort noise)."""
        from core.audio.library_decode import missing_frames
        native = missing_frames(self, frames20)
        if native is not None:
            return native
        out = [self._run(missing=True)[0] for _ in range(int(frames20))]
        return np.concatenate(out) if out else np.zeros(0, dtype=np.int16)
