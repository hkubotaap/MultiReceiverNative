# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""VoicePlayback for AMBE+2 calls in C (native_ui/src/playback_core.c via core.native_receive).

NativePlayback has the interface recording playback and repair use (decode, conceal_missing, upsample,
finish_ralcwi, secret, recording_actions, last_reason) and keeps the whole call state in C. Every step
calls the same C kernels VoicePlayback's helpers call, so the PCM, payloads, actions and reasons are the
same. It takes the default path only: the independent AMBE+2 decoder with regenerated phase, RAW 3600
bursts, and the native kernels VoicePlayback would use itself (``available()``); a stream it does not take
(RALCWI, research engines, unusual metadata) is decoded by VoicePlayback as before (``supports_packet``).
"""
from collections import deque
from functools import lru_cache
import ctypes
import importlib
import math
import time
import uuid

import numpy as np

from core import native_receive
from core.protocol.voice_codec import AMBE2, VOICE_CONTROL_MSG_TYPES
from core.protocol.voice_gaps import MAX_FILLED_FRAMES
from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket

_KERNELS = ("listening_dsp_receive_prepare", "listening_dsp_reception", "listening_dsp_quality_target",
            "listening_dsp_quality_gain", "listening_dsp_packet_gate", "listening_dsp_pending_loss",
            "listening_dsp_block_policy", "listening_dsp_voice_statistics", "listening_dsp_key_quality",
            "listening_dsp_pitch_push", "listening_dsp_pitch_fill", "listening_dsp_pitch_estimate",
            "listening_dsp_decay", "listening_dsp_speech")
_providers = []   # keeps the borrowed BLAS module loaded


@lru_cache(maxsize=1)
def _bound():
    """The receive core with the codec bound, or None when VoicePlayback would not take its own native path."""
    library = native_receive.library()
    if library is None or not hasattr(library, "playback_setup"):
        return None
    try:
        from core.audio import independent_ambe, library_decode, listening_dsp, reception_native
        from core.crypto import native_secret
        module = independent_ambe._load()
        if module is None:
            return None
        fast = importlib.import_module(module.__name__ + ".fast")
        if independent_ambe._decoder_class(module) is not getattr(fast, "PhaseDecoder", None):
            return None
        dsp, decode = listening_dsp.library(), library_decode.library()
        if (dsp is None or not all(hasattr(dsp, name) for name in _KERNELS) or decode is None
                or not hasattr(decode, "library_decode_frame") or reception_native.create() is None):
            return None
        native_secret.library()
        provider = listening_dsp._numpy_dot()
        if provider is None:
            return None
        codec = fast._load(phase=True)
        address = lambda name: ctypes.cast(getattr(codec, name), ctypes.c_void_p).value
        names = ("ambe2_create_shelf", "ambe2_destroy", "ambe2_decode", "ambe2_decode_soft", "ambe2_decode_missing",
                 "ambe2_fec", "ambe2_get_state", "ambe2_set_state")
        library.playback_setup(
            [address(name) for name in names], codec.ambe2_state_size(), ctypes.sizeof(fast.Meta),
            fast.FORMAT_CODES["DIBIT36"], (fast.shelf_gain(False), fast.shelf_gain(True)),
            provider[1].value, provider[2], [value for cell in module.bitio.T.INTERLEAVE for pair in cell for value in pair],
            list(module.bitio.T49_Q), [float(gain) for gain in listening_dsp._decay_gains()], module.NumericInvalid,
            MAX_FILLED_FRAMES)
        library.playback_packet_setup(VoiceBurstPacket, VOICE_FORMAT_RAW_3600, AMBE2, tuple(VOICE_CONTROL_MSG_TYPES))
        _providers.append(provider[0])
        return library
    except (ImportError, OSError, AttributeError, ValueError, RuntimeError):
        return None


def available():
    return _bound() is not None


def option_values(options):
    """The options as VoicePlayback.decode reads them (truthiness, defaults, the AGC coefficients), or None
    when the stream needs VoicePlayback (another engine, odd numbers)."""
    from core.audio.listening_enhance import agc_params
    if options.get("playback_engine", "auto") != "auto":
        return None
    minimum = options.get("playback_quality_min_percent", options.get("crc_min_percent", 0)) or 0
    params = agc_params(options) or {}
    try:
        minimum = float(minimum)
        agc = (params.get("target", .12), params.get("max_gain", 11.2), params.get("floor", .01)) + tuple(
            1 - math.exp(-1 / (s * 8000)) for s in (.05, .02, params.get("release", .8), .1))
        agc = tuple(float(value) for value in agc)
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None
    if not math.isfinite(minimum) or not all(math.isfinite(value) for value in agc):
        return None
    return (bool(options.get("listen_preserve_audio", False)), bool(options.get("rich_undefined_as_voice", False)),
            bool(options.get("soft_voice_fec", True)), bool(options.get("noise_suppression", True)),
            bool(options.get("crc_concealment", True)), bool(options.get("pitch_plc", True)),
            bool(options.get("speaker_agc", True)), bool(options.get("ambe_high_band_shelf", True)), minimum, agc)


def _soft(quality):
    """voice_playback._soft_fec(quality, 4) as (36 bytes, 4 totals), or (None, None)."""
    if not quality.get("soft_fec"):
        return None, None
    from core.audio.voice_playback import _soft_fec
    soft = _soft_fec(quality, 4)
    if soft is None:
        return None, None
    return b"".join(soft[0]), tuple(total for _c0, total in soft[1])


def packet_values(packet):
    """The values VoicePlayback.decode reads from a packet, or None when NativePlayback cannot take it. Read in C
    (playback_packet_values) with the same rules; anything outside plain types goes to the reference below."""
    library = _bound()
    if library is not None:
        values = library.playback_packet_values(packet)
        if values is not NotImplemented:
            return values
    return _reference_packet_values(packet)


def _reference_packet_values(packet):
    quality = packet.quality or {}
    payload, mode, missed, sacch = packet.payload, quality.get("mode", 3), quality.get("missed"), quality.get("sacch")
    if (packet.payload_format != VOICE_FORMAT_RAW_3600 or type(payload) is not bytes or len(payload) != 36
            or quality.get("codec", AMBE2) != AMBE2 or type(mode) is not int or not -2**31 < mode < 2**31
            or not (missed is None or (type(missed) is int and 0 <= missed < 2**62))
            or not (sacch is None or isinstance(sacch, dict)) or type(packet.call_stat) is not int):
        return None
    soft, totals = _soft(quality)
    if totals is not None and not all(-2**62 < total < 2**62 for total in totals):
        return None
    trusted = (sacch or {}).get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES
    known = missed is not None
    return (payload, packet.call_stat, bool(quality.get("crc_ok", True)), bool(quality.get("parity_ok", True)), mode,
            trusted, known, missed if known else 0, int(missed or 0), soft, totals)


def supports_packet(packet):
    return packet_values(packet) is not None


class _Agc:
    """VoicePlayback.agc (SpeechAgc) of a NativePlayback: the state lives in C."""

    def __init__(self, owner):
        self._owner = owner

    def _state(self):
        return self._owner._library.playback_agc(self._owner._core)

    @property
    def gain(self):
        return self._state()[0]

    @property
    def env(self):
        return self._state()[1]

    @property
    def fast_left(self):
        return self._state()[2]

    def new_segment(self):
        self._owner._library.playback_agc_new_segment(self._owner._core)


class _Reception:
    """VoicePlayback.reception (ReceptionQuality) of a NativePlayback: counters and window in C, the
    metadata (session, times, CSM, revisions) here, updated as ReceptionQuality.observe updates them."""

    def __init__(self, owner):
        self._owner = owner
        self.session = uuid.uuid4().hex
        self.started = time.monotonic()
        self.published_revision = 0

    def _meta(self):
        return self._owner._library.playback_meta(self._owner._core)

    @property
    def csm(self):
        return self._meta()[1]

    @property
    def updated(self):
        updated = self._meta()[2]
        return updated if updated else self.started

    @property
    def revision(self):
        return self._meta()[3]

    def _read(self):
        from core.audio.reception_native import State
        state, full, short = self._owner._library.playback_reception(self._owner._core)
        return State.from_buffer_copy(state), full, short

    @property
    def counts(self):
        from core.audio.reception_quality import COUNT_FIELDS
        return dict(zip(COUNT_FIELDS, (int(value) for value in self._read()[0].counts)))

    @property
    def max_gap_ms(self):
        return int(self._read()[0].max_gap_ms)

    @property
    def percent(self):
        value = self._read()[1]
        return None if math.isnan(value) else value

    @property
    def short_percent(self):
        value = self._read()[2]
        return None if math.isnan(value) else value

    def snapshot(self):
        return {"session": self.session, "started": self.started, "updated": self.updated, "csm": self.csm,
                **self.counts, "max_gap_ms": self.max_gap_ms, "window_percent": self.percent}

    def copy_to(self, reception):
        """Make a ReceptionQuality (native counters) continue from this one."""
        from core.audio.reception_quality import COUNT_FIELDS
        state, full, short = self._read()
        if reception._native is None:
            raise RuntimeError("Reception counters are not native")
        reception._native.state = state
        reception._native.rates[0], reception._native.rates[1] = full, short
        dict.update(reception.counts, zip(COUNT_FIELDS, (int(value) for value in state.counts)))
        reception.max_gap_ms = int(state.max_gap_ms)
        for name in ("session", "started", "updated", "csm", "revision", "published_revision"):
            setattr(reception, name, getattr(self, name))


class NativePlayback:
    """One call stream decoded in C (see the module docstring)."""

    def __init__(self, agc_gain=1.0):
        self._library = _bound()
        if self._library is None:
            raise RuntimeError("Native playback is not available")
        self._core = self._library.playback_new(float(agc_gain))
        self.fir_history = None     # upsample() state, as VoicePlayback
        self.previous_sample = 0
        self.vocoder_error = None
        self.agc = _Agc(self)
        self.reception = _Reception(self)

    @property
    def crc_window(self):
        """VoicePlayback.crc_window (the last 25 bursts' CRC), kept in C."""
        return deque(self._library.playback_meta(self._core)[0], maxlen=25)

    def repair_frame_api(self, options):
        """For the native repair loop: (frame API capsule, call handle, options tuple), or None for these options."""
        chosen = option_values(options or {})
        if chosen is None or not hasattr(self._library, "playback_frame_api"):
            return None
        return self._library.playback_frame_api(), self._core, chosen

    def takes(self, packet, key, options):
        """Whether decode() takes this packet, key and options."""
        return type(key) is int and packet_values(packet) is not None and option_values(options or {}) is not None

    @property
    def secret(self):
        value = self._library.playback_state(self._core)[0]
        return None if value < 0 else bool(value)

    @secret.setter
    def secret(self, value):
        self._library.playback_set_secret(self._core, -1 if value is None else int(bool(value)))

    @property
    def last_reason(self):
        return self._library.playback_state(self._core)[1]

    @property
    def recording_actions(self):
        return self._library.playback_state(self._core)[2]

    def decode(self, packet, key=0, options=None, payloads_2450=None):
        chosen = option_values(options or {})
        if chosen is None or type(key) is not int:
            raise RuntimeError("NativePlayback cannot take this packet or these options")
        result = self._library.playback_decode_packet(self._core, packet, key, chosen)
        if result is NotImplemented:   # unusual value types: the reference reads them
            values = _reference_packet_values(packet)
            if values is not None:
                result = self._library.playback_decode(self._core, *values, key, chosen,
                                                       (packet.quality or {}).get("csm"))
        if result is None or result is NotImplemented:
            raise RuntimeError("NativePlayback cannot take this packet or these options")
        pcm, payloads = result
        return np.frombuffer(pcm, np.int16), (payloads if payloads is not None else payloads_2450 or [])

    def conceal_missing(self, frames, options=None):
        chosen = option_values(options or {})
        if chosen is None:
            raise RuntimeError("NativePlayback cannot take these options")
        return np.frombuffer(self._library.playback_conceal(self._core, int(frames), chosen), np.int16)

    def upsample(self, pcm, factor=6, hq=False):
        from core.audio.voice_playback import VoicePlayback
        return VoicePlayback.upsample(self, pcm, factor, hq)

    def finish_ralcwi(self, options=None):
        return np.zeros(0, np.int16)   # AMBE+2 only: no RALCWI look-ahead

    def _drop_ralcwi(self):
        pass

    def handoff(self):
        """A VoicePlayback continuing this call with the whole state (codec, concealment, AGC, reception, key
        analysis): it gives the same output from here on as this object would."""
        from core.audio import independent_ambe
        from core.audio.voice_playback import VoicePlayback
        library, core = self._library, self._core
        gain, env, fast_left = library.playback_agc(core)
        decoder = VoicePlayback(agc_gain=gain)
        codec = library.playback_codec_state(core)
        if codec is not None:
            state, shelf = codec
            engine = independent_ambe.IndependentAmbe(shelf=bool(shelf))
            inner = engine.decoder
            fast = importlib.import_module(type(inner).__module__)
            inner._lib.ambe2_set_state(inner._h, ctypes.byref(fast.State.from_buffer_copy(state)))
            decoder.engine = engine
        decoder.agc.env, decoder.agc.fast_left = env, fast_left
        (secret, decoder.data_run, in_data, mismatch, decoder.analysis_key, decoder.conceal_run, rows,
         quality_low, decoder.quality_target, decoder.quality_gain) = library.playback_handoff(core)
        decoder.secret = None if secret < 0 else bool(secret)
        decoder.in_data, decoder.key_mismatch, decoder.quality_low = bool(in_data), bool(mismatch), bool(quality_low)
        decoder.voice_quality.extend(rows)
        good, history, lost, position, periods, period, prefed, lost_pcm = library.playback_concealment(core)
        decoder.last_good = None if good is None else np.frombuffer(good, np.int16).copy()
        plc = decoder.plc
        plc.history = np.frombuffer(history, np.float64).copy()
        plc.lost, plc.position, plc.periods, plc.period = lost, position, periods, period
        decoder.ambe2_prefed = prefed
        decoder.ambe2_lost_pcm = None if lost_pcm is None else np.frombuffer(lost_pcm, np.int16).copy()
        decoder.crc_window.extend(self.crc_window)
        decoder.last_reason = self.last_reason
        decoder.recording_actions = list(self.recording_actions)
        decoder.previous_sample = self.previous_sample
        decoder.fir_history = None if self.fir_history is None else self.fir_history.copy()
        self.reception.copy_to(decoder.reception)
        return decoder

    def close(self):
        """As VoicePlayback.close(): drop the codec; the object stays usable (the service keeps closed decoders of
        idle calls) and the next decode makes a new codec."""
        if self._core is not None:
            self._library.playback_close_codec(self._core)


class LivePlayback:
    """A live call's decoder: NativePlayback while it takes the call's packets, key and options; at the first one
    it does not take (another playback engine, unusual metadata), the call continues on a VoicePlayback handed the
    call's state (NativePlayback.handoff). Without the native core it is a VoicePlayback from the start."""

    def __init__(self, agc_gain=1.0):
        from core.audio.voice_playback import VoicePlayback
        self._decoder = NativePlayback(agc_gain) if available() else VoicePlayback(agc_gain=agc_gain)

    @property
    def native(self):
        return isinstance(self._decoder, NativePlayback)

    def _hand_off(self):
        native, self._decoder = self._decoder, self._decoder.handoff()
        native.close()

    def decode(self, packet, key=0, options=None, payloads_2450=None):
        if self.native and not self._decoder.takes(packet, key, options):
            self._hand_off()
        return self._decoder.decode(packet, key, options, payloads_2450)

    def repair_frame_api(self, options):
        """The C frame API while the call is on the C core (the native repair loop stops using it, for good, at the
        first frame it does not take and calls decode(), which hands the call over)."""
        return self._decoder.repair_frame_api(options) if self.native else None

    def conceal_missing(self, frames, options=None):
        if self.native and option_values(options or {}) is None:
            self._hand_off()
        return self._decoder.conceal_missing(frames, options)

    @property
    def secret(self):
        return self._decoder.secret

    @secret.setter
    def secret(self, value):
        self._decoder.secret = value

    def __getattr__(self, name):   # agc, reception, crc_window, last_reason, recording_actions, upsample, ...
        if name == "_decoder":
            raise AttributeError(name)
        return getattr(self._decoder, name)

    def close(self):
        self._decoder.close()
