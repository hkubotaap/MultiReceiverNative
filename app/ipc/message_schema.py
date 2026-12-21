# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
from dataclasses import dataclass
import json
import struct

import numpy as np
from core.crypto.secret_key import pack_secret_key, split_secret_key


def _secret_wire_key(series, code):
    # The formerly reserved last header byte carries the series. Standard
    # packets remain byte-for-byte compatible with the old 16-byte format.
    if code > 32767:
        raise ValueError("Invalid secret code on wire")
    return pack_secret_key(series, code)


MESSAGE_VERSION = 1
MSG_TYPE_FRAME = 1
MSG_TYPE_VOICE_BURST = 2
MSG_TYPE_STATUS = 3
MSG_TYPE_SECRET_CRACK_REQUEST = 4
MSG_TYPE_SECRET_CRACK_RESULT = 5
MSG_TYPE_CONTROL_SQUELCH = 6
MSG_TYPE_CONTROL_GAIN = 7
# Message type 8 is reserved for the removed IQ capture command.
MSG_TYPE_CONTROL_CORRECT_IQ = 11
MSG_TYPE_VOICE_QUALITY = 9
MSG_TYPE_CONTROL_HACKRF_GAIN = 10
MSG_TYPE_CONTROL_FREQ_AUTO = 12
MSG_TYPE_CONTROL_BAND = 13
MSG_TYPE_CONTROL_IQ_CAPTURE = 14
MSG_TYPE_CONTROL_AUTO_GAIN = 15
MSG_TYPE_CONTROL_CALL_CHANNELS = 16
MSG_TYPE_CONTROL_EYE_CHANNELS = 17

FRAME_FLAG_SYNC_DETECTED = 1 << 0
FRAME_FLAG_CLIPPED = 1 << 1
FRAME_FLAG_CONFIDENCE_LOW = 1 << 2
# Symbols are soft values in 1/16 level units (frame_layout.encode_soft_symbols)
# rather than hard +-1/+-3.
FRAME_FLAG_SOFT_SYMBOLS = 1 << 3
# Flywheel probe (on unless STD_T98_FLYWHEEL_PROBE=0): cut at the slot where
# a call's next frame was due although no sync word was detected there. The
# protocol service must not decode it as a received frame: it validates it
# and forwards only a recovered voice burst (quality["recovered"]).
FRAME_FLAG_FLYWHEEL = 1 << 4
# 通話の頭の同期バースト探し: a sync burst (F=0) found afterwards in the
# channel's kept matched-filter output when its call's first frame came in
# (core/rf/sync_lookback.py). Sent just before that frame; decoded as usual.
FRAME_FLAG_LOOKBACK = 1 << 5
# 同期バーストの重ね合わせ: a LOOKBACK sync burst whose PICH was decoded from two
# failed bursts of the channel added together (core.rf.sync_lookback.BurstCombiner).
FRAME_FLAG_COMBINED = 1 << 6
# The on-air symbols are inverted (observed on ALINCO RALCWI). Symbols on
# the wire remain as received; protocol decoders normalize them exactly once.
FRAME_FLAG_INVERTED = 1 << 7
# The symbols are several 192-symbol candidates of one frame slot: the standard
# chain's frame, its re-extraction from the matched-filter ring (フレームの切り出し
# 直し, core/rf/frame_refine.py), and with 両方式で復調 (--dual-demod) the weak
# chain's frame and its re-extraction, in that order, whichever exist. The
# protocol service keeps the best one (core/protocol/dual_select.py).
FRAME_FLAG_DUAL = 1 << 8
# さかのぼり回収 (core/rf/sync_word_correlator.py): a frame before a transmission's
# first detected one, read again from the matched-filter ring and sent ahead of it as
# an ordinary detected frame (same station by its SACCH). Informational only.
FRAME_FLAG_BACKFILL = 1 << 9

VOICE_FORMAT_RAW_3600 = 1
VOICE_FORMAT_AMBE_2450 = 2

VOICE_BURST_BLOCK_BYTES_RAW_3600 = 9
VOICE_BURST_BLOCK_BYTES_AMBE_2450 = 7

STATUS_SOURCE_PROTOCOL = 1
STATUS_SOURCE_AUDIO = 2
STATUS_SOURCE_LAUNCHER = 3
STATUS_SOURCE_SECRET = 4
STATUS_SOURCE_RF = 5

SECRET_RESULT_NONE = 0
SECRET_RESULT_CURRENT_KEY = 1
SECRET_RESULT_GLOBAL_CACHE = 2
SECRET_RESULT_FULL_SEARCH = 3

FRAME_HEADER = struct.Struct("<HHIQHHHH")
VOICE_HEADER = struct.Struct("<HHIHBHIBB")
STATUS_HEADER = struct.Struct("<HHIQHHI")
SECRET_REQUEST_HEADER = struct.Struct("<HHIHHHBB")
SECRET_RESULT_HEADER = struct.Struct("<HHIHHHBB")
CONTROL_SQUELCH_HEADER = struct.Struct("<HHf")
CONTROL_GAIN_HEADER = struct.Struct("<HHBf")
CONTROL_HACKRF_GAIN_HEADER = struct.Struct("<HHBBBB")
CONTROL_BAND_HEADER = struct.Struct("<HHdH")
CONTROL_IQ_CAPTURE_HEADER = struct.Struct("<HHdH")   # seconds, path length; the UTF-8 path follows
CONTROL_AUTO_GAIN_HEADER = struct.Struct("<HHBf")    # call hold, ceiling dB (0 = none)
CONTROL_CALL_CHANNELS_HEADER = struct.Struct("<HHBH")  # only, count; count uint32 raster Hz follow
CONTROL_EYE_CHANNELS_HEADER = struct.Struct("<HHBH")   # include idle, count; count uint16 channel indices follow

SECRET_BURST_BYTES_AMBE_2450 = VOICE_BURST_BLOCK_BYTES_AMBE_2450 * 4


def _voice_payload_block_size(payload_format: int) -> int:
    if payload_format == VOICE_FORMAT_RAW_3600:
        return VOICE_BURST_BLOCK_BYTES_RAW_3600
    if payload_format == VOICE_FORMAT_AMBE_2450:
        return VOICE_BURST_BLOCK_BYTES_AMBE_2450
    raise ValueError(f"Unsupported voice payload format: {payload_format}")


@dataclass(frozen=True)
class FramePacket:
    sequence: int
    monotonic_ns: int
    channel_id: int
    flags: int
    symbols: np.ndarray
    # Frame slots on this channel with no detected sync since its previous
    # frame (same transmission). Carried in the formerly reserved field.
    missed: int = 0

    def encode(self) -> bytes:
        symbols = np.asarray(self.symbols, dtype=np.int8)
        return FRAME_HEADER.pack(
            MESSAGE_VERSION,
            MSG_TYPE_FRAME,
            self.sequence,
            self.monotonic_ns,
            self.channel_id,
            self.flags,
            symbols.size,
            max(0, min(0xFFFF, int(self.missed))),
        ) + symbols.tobytes()

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) < FRAME_HEADER.size:
            raise ValueError("Frame packet is shorter than the header size.")

        version, msg_type, sequence, monotonic_ns, channel_id, flags, symbol_count, missed = FRAME_HEADER.unpack(
            payload[: FRAME_HEADER.size]
        )
        if version != MESSAGE_VERSION:
            raise ValueError(f"Unsupported message version: {version}")
        if msg_type != MSG_TYPE_FRAME:
            raise ValueError(f"Unsupported message type: {msg_type}")

        expected_size = FRAME_HEADER.size + symbol_count
        if len(payload) != expected_size:
            raise ValueError(
                f"Frame packet size mismatch: expected {expected_size} bytes, got {len(payload)} bytes."
            )

        symbols = np.frombuffer(payload[FRAME_HEADER.size:], dtype=np.int8, count=symbol_count).copy()
        return cls(
            sequence=sequence,
            monotonic_ns=monotonic_ns,
            channel_id=channel_id,
            flags=flags,
            symbols=symbols,
            missed=missed,
        )


@dataclass(frozen=True)
class VoiceBurstPacket:
    sequence: int
    channel_id: int
    call_stat: int
    key_id: int
    burst_index: int
    payload_format: int
    payload: bytes
    quality: dict | None = None

    def encode(self) -> bytes:
        block_size = _voice_payload_block_size(self.payload_format)
        if len(self.payload) % block_size != 0:
            raise ValueError(
                f"Voice burst payload size {len(self.payload)} is not a multiple of {block_size} bytes."
            )

        block_count = len(self.payload) // block_size
        if block_count > 0xFF:
            raise ValueError("Voice burst block count exceeds the header limit.")

        return VOICE_HEADER.pack(
            MESSAGE_VERSION,
            MSG_TYPE_VOICE_QUALITY if self.quality is not None else MSG_TYPE_VOICE_BURST,
            self.sequence,
            self.channel_id,
            self.call_stat,
            self.key_id,
            self.burst_index,
            block_count,
            self.payload_format,
        ) + (self._quality_bytes() if self.quality is not None else b"") + self.payload

    def _quality_bytes(self):
        data = json.dumps(self.quality, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > 4096:
            raise ValueError("Voice quality metadata is too large.")
        return struct.pack("<H", len(data)) + data

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) < VOICE_HEADER.size:
            raise ValueError("Voice burst packet is shorter than the header size.")

        version, msg_type, sequence, channel_id, call_stat, key_id, burst_index, block_count, payload_format = VOICE_HEADER.unpack(
            payload[: VOICE_HEADER.size]
        )
        if version != MESSAGE_VERSION:
            raise ValueError(f"Unsupported message version: {version}")
        if msg_type not in (MSG_TYPE_VOICE_BURST, MSG_TYPE_VOICE_QUALITY):
            raise ValueError(f"Unsupported message type: {msg_type}")

        burst_payload = payload[VOICE_HEADER.size:]
        quality = None
        if msg_type == MSG_TYPE_VOICE_QUALITY:
            if len(burst_payload) < 2:
                raise ValueError("Missing voice quality length.")
            size = struct.unpack_from("<H", burst_payload)[0]
            if size > 4096 or len(burst_payload) < 2 + size:
                raise ValueError("Invalid voice quality length.")
            quality = json.loads(burst_payload[2:2 + size])
            if not isinstance(quality, dict):
                raise ValueError("Voice quality must be an object.")
            burst_payload = burst_payload[2 + size:]
        block_size = _voice_payload_block_size(payload_format)
        if block_count * block_size != len(burst_payload):
            raise ValueError("Voice burst payload size mismatch.")

        return cls(
            sequence=sequence,
            channel_id=channel_id,
            call_stat=call_stat,
            key_id=key_id,
            burst_index=burst_index,
            payload_format=payload_format,
            payload=burst_payload,
            quality=quality,
        )


@dataclass(frozen=True)
class StatusPacket:
    sequence: int
    monotonic_ns: int
    source: int
    channel_id: int
    payload: bytes

    def encode(self) -> bytes:
        return STATUS_HEADER.pack(
            MESSAGE_VERSION,
            MSG_TYPE_STATUS,
            self.sequence,
            self.monotonic_ns,
            self.source,
            self.channel_id,
            len(self.payload),
        ) + self.payload

    def to_dict(self):
        return json.loads(self.payload.decode("utf-8"))

    @classmethod
    def from_dict(cls, sequence: int, monotonic_ns: int, source: int, channel_id: int, payload_dict: dict):
        payload = json.dumps(payload_dict, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        return cls(
            sequence=sequence,
            monotonic_ns=monotonic_ns,
            source=source,
            channel_id=channel_id,
            payload=payload,
        )

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) < STATUS_HEADER.size:
            raise ValueError("Status packet is shorter than the header size.")

        version, msg_type, sequence, monotonic_ns, source, channel_id, payload_length = STATUS_HEADER.unpack(
            payload[: STATUS_HEADER.size]
        )
        if version != MESSAGE_VERSION:
            raise ValueError(f"Unsupported message version: {version}")
        if msg_type != MSG_TYPE_STATUS:
            raise ValueError(f"Unsupported message type: {msg_type}")

        status_payload = payload[STATUS_HEADER.size:]
        if len(status_payload) != payload_length:
            raise ValueError("Status payload size mismatch.")

        return cls(
            sequence=sequence,
            monotonic_ns=monotonic_ns,
            source=source,
            channel_id=channel_id,
            payload=status_payload,
        )


@dataclass(frozen=True)
class SecretCrackRequestPacket:
    sequence: int
    channel_id: int
    session_id: int
    current_key: int
    burst_count: int
    payload: bytes

    def encode(self) -> bytes:
        split_secret_key(self.current_key)
        if self.burst_count <= 0 or self.burst_count > 0xFF:
            raise ValueError("Secret crack request burst count must be between 1 and 255.")

        expected_size = self.burst_count * SECRET_BURST_BYTES_AMBE_2450
        if len(self.payload) != expected_size:
            raise ValueError(
                f"Secret crack request payload size mismatch: expected {expected_size} bytes, got {len(self.payload)} bytes."
            )

        return SECRET_REQUEST_HEADER.pack(
            MESSAGE_VERSION,
            MSG_TYPE_SECRET_CRACK_REQUEST,
            self.sequence,
            self.channel_id,
            self.session_id,
            self.current_key & 0x7fff,
            self.burst_count,
            self.current_key >> 15,
        ) + self.payload

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) < SECRET_REQUEST_HEADER.size:
            raise ValueError("Secret crack request packet is shorter than the header size.")

        version, msg_type, sequence, channel_id, session_id, current_key, burst_count, series = SECRET_REQUEST_HEADER.unpack(
            payload[: SECRET_REQUEST_HEADER.size]
        )
        if version != MESSAGE_VERSION:
            raise ValueError(f"Unsupported message version: {version}")
        if msg_type != MSG_TYPE_SECRET_CRACK_REQUEST:
            raise ValueError(f"Unsupported message type: {msg_type}")

        burst_payload = payload[SECRET_REQUEST_HEADER.size:]
        expected_size = burst_count * SECRET_BURST_BYTES_AMBE_2450
        if len(burst_payload) != expected_size:
            raise ValueError("Secret crack request payload size mismatch.")

        return cls(
            sequence=sequence,
            channel_id=channel_id,
            session_id=session_id,
            current_key=_secret_wire_key(series, current_key),
            burst_count=burst_count,
            payload=burst_payload,
        )


@dataclass(frozen=True)
class SecretCrackResultPacket:
    sequence: int
    channel_id: int
    session_id: int
    resolved_key: int
    result_source: int

    def encode(self) -> bytes:
        split_secret_key(self.resolved_key)
        return SECRET_RESULT_HEADER.pack(
            MESSAGE_VERSION,
            MSG_TYPE_SECRET_CRACK_RESULT,
            self.sequence,
            self.channel_id,
            self.session_id,
            self.resolved_key & 0x7fff,
            self.result_source,
            self.resolved_key >> 15,
        )

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) != SECRET_RESULT_HEADER.size:
            raise ValueError("Secret crack result packet size mismatch.")

        version, msg_type, sequence, channel_id, session_id, resolved_key, result_source, series = SECRET_RESULT_HEADER.unpack(
            payload
        )
        if version != MESSAGE_VERSION:
            raise ValueError(f"Unsupported message version: {version}")
        if msg_type != MSG_TYPE_SECRET_CRACK_RESULT:
            raise ValueError(f"Unsupported message type: {msg_type}")

        return cls(
            sequence=sequence,
            channel_id=channel_id,
            session_id=session_id,
            resolved_key=_secret_wire_key(series, resolved_key),
            result_source=result_source,
        )


@dataclass(frozen=True)
class ControlSquelchPacket:
    """GUI -> backend: set the per-channel squelch threshold live.

    Sent over the control socket (see ipc.transport.uds_seqpacket), the
    reverse direction of the status socket, so the backend can be re-tuned
    without restarting the flowgraph.
    """

    threshold_db: float

    def encode(self) -> bytes:
        return CONTROL_SQUELCH_HEADER.pack(
            MESSAGE_VERSION,
            MSG_TYPE_CONTROL_SQUELCH,
            self.threshold_db,
        )

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) != CONTROL_SQUELCH_HEADER.size:
            raise ValueError("Control squelch packet size mismatch.")

        version, msg_type, threshold_db = CONTROL_SQUELCH_HEADER.unpack(payload)
        if version != MESSAGE_VERSION:
            raise ValueError(f"Unsupported message version: {version}")
        if msg_type != MSG_TYPE_CONTROL_SQUELCH:
            raise ValueError(f"Unsupported message type: {msg_type}")

        return cls(threshold_db=threshold_db)


# ControlGainPacket's mode byte: fixed gain, the device's own AGC, or this
# program's level controller (core.rf.auto_gain) driving the gain itself.
GAIN_MODE_MANUAL, GAIN_MODE_HARDWARE_AGC, GAIN_MODE_SOFTWARE = 0, 1, 2


@dataclass(frozen=True)
class ControlGainPacket:
    auto: bool
    gain_db: float
    hardware_agc: bool = True   # in auto: the device's AGC, not our controller

    def encode(self) -> bytes:
        if not self.auto:
            mode = GAIN_MODE_MANUAL
        else:
            mode = GAIN_MODE_HARDWARE_AGC if self.hardware_agc else GAIN_MODE_SOFTWARE
        return CONTROL_GAIN_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_GAIN, mode, self.gain_db)

    @classmethod
    def decode(cls, payload: bytes):
        if len(payload) != CONTROL_GAIN_HEADER.size:
            raise ValueError("Control gain packet size mismatch.")
        version, kind, mode, gain_db = CONTROL_GAIN_HEADER.unpack(payload)
        if version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_GAIN or mode not in (0, 1, 2):
            raise ValueError("Invalid control gain packet.")
        return cls(mode != GAIN_MODE_MANUAL, gain_db, mode != GAIN_MODE_SOFTWARE)


@dataclass(frozen=True)
class ControlHackRFGainPacket:
    auto: bool
    lna_gain: int
    vga_gain: int
    amp: bool

    def encode(self) -> bytes:
        from core.rf.hackrf_gain import HackRFGains
        gains = HackRFGains(self.lna_gain, self.vga_gain, self.amp)
        if not isinstance(self.auto, bool):
            raise ValueError("HackRF auto mode must be a boolean")
        return CONTROL_HACKRF_GAIN_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_HACKRF_GAIN,
                                              self.auto, int(gains.lna), int(gains.vga), gains.amp)

    @classmethod
    def decode(cls, payload):
        from core.rf.hackrf_gain import HackRFGains
        if len(payload) != CONTROL_HACKRF_GAIN_HEADER.size:
            raise ValueError("Control HackRF gain packet size mismatch")
        version, kind, auto, lna, vga, amp = CONTROL_HACKRF_GAIN_HEADER.unpack(payload)
        if version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_HACKRF_GAIN or auto not in (0, 1) or amp not in (0, 1):
            raise ValueError("Invalid control HackRF gain packet")
        HackRFGains(lna, vga, bool(amp))
        return cls(bool(auto), lna, vga, bool(amp))


@dataclass(frozen=True)
class ControlCorrectIQPacket:
    enabled: bool

    def encode(self):
        if not isinstance(self.enabled, bool):
            raise ValueError("Correct IQ mode must be a boolean")
        return struct.pack("<HHB", MESSAGE_VERSION, MSG_TYPE_CONTROL_CORRECT_IQ, self.enabled)

    @classmethod
    def decode(cls, payload):
        if len(payload) != 5:
            raise ValueError("Invalid Correct IQ control size")
        version, kind, enabled = struct.unpack("<HHB", payload)
        if version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_CORRECT_IQ or enabled not in (0, 1):
            raise ValueError("Invalid Correct IQ control packet")
        return cls(bool(enabled))


@dataclass(frozen=True)
class ControlFreqAutoPacket:
    """Switch automatic frequency correction on/off in a running backend."""
    enabled: bool

    def encode(self):
        if not isinstance(self.enabled, bool):
            raise ValueError("Automatic frequency correction mode must be a boolean")
        return struct.pack("<HHB", MESSAGE_VERSION, MSG_TYPE_CONTROL_FREQ_AUTO, self.enabled)

    @classmethod
    def decode(cls, payload):
        if len(payload) != 5:
            raise ValueError("Invalid frequency auto control size")
        version, kind, enabled = struct.unpack("<HHB", payload)
        if version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_FREQ_AUTO or enabled not in (0, 1):
            raise ValueError("Invalid frequency auto control packet")
        return cls(bool(enabled))


@dataclass(frozen=True)
class ControlAutoGainPacket:
    """Software auto gain options: 通話中は上げない and 上限ゲイン (0 = the device's range)."""
    call_hold: bool
    max_gain_db: float = 0.0

    def encode(self):
        if not isinstance(self.call_hold, bool) or not np.isfinite(self.max_gain_db) or self.max_gain_db < 0:
            raise ValueError("Invalid auto gain options")
        return CONTROL_AUTO_GAIN_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_AUTO_GAIN, self.call_hold,
                                             float(self.max_gain_db))

    @classmethod
    def decode(cls, payload):
        if len(payload) != CONTROL_AUTO_GAIN_HEADER.size:
            raise ValueError("Invalid auto gain control size")
        version, kind, call_hold, max_gain_db = CONTROL_AUTO_GAIN_HEADER.unpack(payload)
        if (version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_AUTO_GAIN or call_hold not in (0, 1)
                or not np.isfinite(max_gain_db) or max_gain_db < 0):
            raise ValueError("Invalid auto gain control packet")
        return cls(bool(call_hold), float(max_gain_db))


@dataclass(frozen=True)
class ControlCallChannelsPacket:
    """Channels whose transmissions count as a call for 通話中は上げない (raster Hz):
    only these when ``only``, else every channel but these."""
    frequencies: tuple
    only: bool = False

    def encode(self):
        frequencies = [int(round(f)) for f in self.frequencies]
        if (not isinstance(self.only, bool) or len(frequencies) > 0xFFFF
                or any(not 0 < f <= 0xFFFFFFFF for f in frequencies)):
            raise ValueError("Invalid call channels")
        return (CONTROL_CALL_CHANNELS_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_CALL_CHANNELS, self.only,
                                                  len(frequencies))
                + struct.pack(f"<{len(frequencies)}I", *frequencies))

    @classmethod
    def decode(cls, payload):
        size = CONTROL_CALL_CHANNELS_HEADER.size
        if len(payload) < size:
            raise ValueError("Invalid call channels control size")
        version, kind, only, count = CONTROL_CALL_CHANNELS_HEADER.unpack(payload[:size])
        if (version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_CALL_CHANNELS or only not in (0, 1)
                or len(payload) != size + 4 * count):
            raise ValueError("Invalid call channels control packet")
        frequencies = struct.unpack(f"<{count}I", payload[size:])
        if any(f == 0 for f in frequencies):
            raise ValueError("Invalid call channels control packet")
        return cls(tuple(frequencies), bool(only))


@dataclass(frozen=True)
class ControlEyeChannelsPacket:
    """アイパターン: the channel indices whose eye the RF backend draws (empty = none).
    ``include_idle`` also draws channels without a call (noise)."""
    channels: tuple
    include_idle: bool = False

    def encode(self):
        channels = [int(c) for c in self.channels]
        if (not isinstance(self.include_idle, bool) or len(channels) > 0xFFFF
                or any(not 0 <= c <= 0xFFFF for c in channels)):
            raise ValueError("Invalid eye channels")
        return (CONTROL_EYE_CHANNELS_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_EYE_CHANNELS, self.include_idle,
                                                 len(channels))
                + struct.pack(f"<{len(channels)}H", *channels))

    @classmethod
    def decode(cls, payload):
        size = CONTROL_EYE_CHANNELS_HEADER.size
        if len(payload) < size:
            raise ValueError("Invalid eye channels control size")
        version, kind, include_idle, count = CONTROL_EYE_CHANNELS_HEADER.unpack(payload[:size])
        if (version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_EYE_CHANNELS or include_idle not in (0, 1)
                or len(payload) != size + 2 * count):
            raise ValueError("Invalid eye channels control packet")
        return cls(struct.unpack(f"<{count}H", payload[size:]), bool(include_idle))


@dataclass(frozen=True)
class ControlBandPacket:
    """Move a running backend to another raster of the same geometry (receive band).

    The backend rescales its own applied calibration to the new frequency.
    """
    center_hz: float
    num_channels: int

    def encode(self):
        if not (np.isfinite(self.center_hz) and self.center_hz > 0) or not 1 <= int(self.num_channels) <= 0xFFFF:
            raise ValueError("Invalid band control values")
        return CONTROL_BAND_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_BAND, float(self.center_hz),
                                        int(self.num_channels))

    @classmethod
    def decode(cls, payload):
        if len(payload) != CONTROL_BAND_HEADER.size:
            raise ValueError("Invalid band control size")
        version, kind, center_hz, num_channels = CONTROL_BAND_HEADER.unpack(payload)
        if (version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_BAND or not np.isfinite(center_hz)
                or center_hz <= 0 or num_channels < 1):
            raise ValueError("Invalid band control packet")
        return cls(center_hz, num_channels)


@dataclass(frozen=True)
class ControlIqCapturePacket:
    """Record the RF backend's channelizer input (the --replay format) for ``seconds`` into ``path``."""
    seconds: float
    path: str

    def encode(self):
        path = self.path.encode("utf-8")
        if not (np.isfinite(self.seconds) and 0 < self.seconds <= 3600) or not 0 < len(path) <= 0xFFFF:
            raise ValueError("Invalid IQ capture values")
        return CONTROL_IQ_CAPTURE_HEADER.pack(MESSAGE_VERSION, MSG_TYPE_CONTROL_IQ_CAPTURE, float(self.seconds),
                                              len(path)) + path

    @classmethod
    def decode(cls, payload):
        if len(payload) < CONTROL_IQ_CAPTURE_HEADER.size:
            raise ValueError("Invalid IQ capture size")
        version, kind, seconds, length = CONTROL_IQ_CAPTURE_HEADER.unpack(payload[:CONTROL_IQ_CAPTURE_HEADER.size])
        path = payload[CONTROL_IQ_CAPTURE_HEADER.size:]
        if (version != MESSAGE_VERSION or kind != MSG_TYPE_CONTROL_IQ_CAPTURE or len(path) != length
                or not np.isfinite(seconds) or not 0 < seconds <= 3600):
            raise ValueError("Invalid IQ capture packet")
        return cls(seconds, path.decode("utf-8"))
