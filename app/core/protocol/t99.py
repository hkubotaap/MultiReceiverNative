# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ARIB STD-T99 (デジタル小電力コミュニティ無線) frames: voice slots and the call's identity.

STD-T99 shares the STD-T98 air interface (2400 symbol/s 4値FSK, 192-symbol frames, sync word
CDF59, PN9 whitening from 0x0E4), so the RF backend and protocol service receive it unchanged and
deliver every traffic frame (T98 F=1) with its dewhitened 384 bits (``frame_dw_hex``). The fields
behind the sync word differ (STD-T99 4.1-E1 Annex 2 §4.1.7–4.2, checked against its test 1-1):

* RICH: F(2) M(2) O(2) reserved P, P = even parity of F and M (core.protocol.t102.decode_rich).
  F=10 SC: M=10 voice superframe (O: which halves are TCH), M=01 control only (end of call etc.).
* SACCH: W8 (structure id 2 + group 6) + D18, CRC-6; on M=10 four frames 11,10,01,00 make one
  72-bit message. FACCH: 80 bits, CRC-12 (t102 FACCH1 coding).
* TCH: 72 bits per 20 ms in slots [96,168) [168,240) [240,312) [312,384); TOKUDER voice.

Device IDs are 7-bit maker + 21-bit unit ("127-0123456"); names are 12 bytes of Shift-JIS with a
CRC-32 (§4.2.4.9). Values from CRC-failed blocks are never taken.
"""
from dataclasses import dataclass, field

import numpy as np

from core.protocol import t102

FRAME_BITS = 384
SW_BITS = 20
TCH_BITS = 72
SLOTS = 4

# Message types (low 5 bits of the first byte).
MSG_VOICE, MSG_END, MSG_IDLE = 0x01, 0x02, 0x04
MSG_REMOTE, MSG_POSITION_REQUEST, MSG_GPS1, MSG_GPS2, MSG_ID_REQUEST, MSG_NAME = 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D
MESSAGE_NAMES = {MSG_VOICE: "音声通信", MSG_END: "終話", MSG_IDLE: "アイドル", MSG_REMOTE: "遠隔送信要求",
                 MSG_POSITION_REQUEST: "位置要求", MSG_GPS1: "位置通知", MSG_GPS2: "GPS data2",
                 MSG_ID_REQUEST: "機器ID要求", MSG_NAME: "発信者名"}
ID_MESSAGES = (MSG_VOICE, MSG_END, MSG_REMOTE, MSG_POSITION_REQUEST, MSG_ID_REQUEST)
KIND_GROUP, KIND_INDIVIDUAL = 0b001, 0b100
EMERGENCY_LABELS = {1: "緊急1（応答前）", 2: "緊急2（応答後・継続）", 3: "緊急応答"}
CODEC_TOKUDER = 0
NAME_HOLD_SECONDS = 2.0


def bits_value(bits) -> int:
    value = 0
    for bit in bits:
        value = (value << 1) | (int(bit) & 1)
    return value


def device_id(raw: int) -> str:
    """28-bit device ID as maker-unit, e.g. 127-0123456."""
    return f"{(raw >> 21) & 0x7F:03d}-{raw & 0x1FFFFF:07d}"


def frame_bits(frame_dw_hex):
    """The 384 dewhitened bits of a voice packet's ``frame_dw_hex`` (uint8 0/1), or None."""
    if not isinstance(frame_dw_hex, str) or len(frame_dw_hex) != FRAME_BITS // 4:
        return None
    try:
        raw = bytes.fromhex(frame_dw_hex)
    except ValueError:
        return None
    return np.unpackbits(np.frombuffer(raw, np.uint8))


def _soft(bits):
    return 1.0 - 2.0 * np.asarray(bits, np.float64)   # t102 convention: positive = bit 0


@dataclass
class Frame:
    rich: t102.Rich
    sacch: t102.Coded | None
    tch: list            # four 72-bit arrays (uint8) or None (FACCH half / not voice)
    facch: list          # t102.Coded per FACCH half

    @property
    def voice(self) -> bool:
        """F=10 M=10: an SC of the voice superframe (both halves FACCH still keep the call's time)."""
        return self.rich.parity_ok and self.rich.F == 2 and self.rich.M == 2

    @property
    def control_only(self) -> bool:
        """F=10 M=01: a non-superframe SC (end of call, requests, idle)."""
        return self.rich.parity_ok and self.rich.F == 2 and self.rich.M == 1 and self.rich.O == 0

    @property
    def sacch_mode(self) -> int:
        return self.rich.M


def parse(bits) -> Frame:
    """One dewhitened 384-bit frame (SW first)."""
    bits = np.asarray(bits, np.uint8)
    if bits.shape != (FRAME_BITS,):
        raise ValueError("STD-T99のフレームは384 bitです")
    body = _soft(bits[SW_BITS:])
    rich = t102.decode_rich(body[:16])
    frame = Frame(rich, None, [None] * SLOTS, [])
    if not (rich.parity_ok and rich.F == 2 and rich.M in (1, 2)):
        return frame
    frame.sacch = t102.decode_sacch(body[16:76])
    halves = (96, 240)
    tch_halves = rich.tch_halves if rich.M == 2 else (False, False)
    for index, (start, is_tch) in enumerate(zip(halves, tch_halves)):
        if is_tch:
            frame.tch[2 * index] = bits[start:start + TCH_BITS].copy()
            frame.tch[2 * index + 1] = bits[start + TCH_BITS:start + 2 * TCH_BITS].copy()
        else:
            frame.facch.append(t102.decode_facch1(body[start - SW_BITS:start - SW_BITS + 144]))
    return frame


def crc32(data: bytes) -> int:
    """The name CRC: x^32+x^26+...+1 (0x04C11DB7), init all ones, MSB first, no reflection or xorout."""
    reg = 0xFFFFFFFF
    for byte in data:
        for shift in range(7, -1, -1):
            feedback = ((reg >> 31) ^ (byte >> shift)) & 1
            reg = (reg << 1) & 0xFFFFFFFF
            if feedback:
                reg ^= 0x04C11DB7
    return reg


def _bytes(bits) -> bytes:
    return bytes(bits_value(bits[i:i + 8]) for i in range(0, len(bits), 8))


@dataclass
class CallInfo:
    """What one channel's current transmission says about itself (reset at each new call)."""
    source: str = ""
    destination: str = ""
    kind: int | None = None
    group: int | None = None
    emergency: int = 0
    name: str = ""
    codec: int | None = None
    last_message: int | None = None
    ended: bool = False
    _sacch: list = field(default_factory=list)
    _destination_id: str = ""
    _name_parts: dict = field(default_factory=dict)

    # ------------------------------------------------------------ SACCH
    def sacch(self, coded, mode, now=0.0):
        if coded is None or not coded.crc_ok:
            self._sacch.clear()
            return
        bits = list(coded.bits)
        structure, group, data = bits_value(bits[0:2]), bits_value(bits[2:8]), bits[8:26]
        if mode == 1:   # non-superframe: one 18-bit message (idle etc.); no identity in it
            self._sacch.clear()
            return
        if self.group != group:
            self._sacch.clear()
        self.group = group
        expected = 3 - len(self._sacch)
        if structure == 3:
            self._sacch = [data]
        elif structure == expected and self._sacch:
            self._sacch.append(data)
        else:
            self._sacch.clear()
            return
        if len(self._sacch) == 4:
            message = [bit for part in self._sacch for bit in part]
            self._sacch.clear()
            self.message(message, now)
            self._refresh_destination()

    # ------------------------------------------------------- messages
    def message(self, bits, now=0.0):
        """A CRC-checked 72-bit SACCH message or 80-bit FACCH information block."""
        bits = list(bits)
        kind_bits, message_type = bits_value(bits[0:3]), bits_value(bits[3:8])
        self.last_message = message_type
        if message_type == MSG_NAME:
            self._name(bits, now)
            return
        if message_type in ID_MESSAGES:
            self.kind = kind_bits
            self.source = device_id(bits_value(bits[8:36]))
            self._destination_id = device_id(bits_value(bits[36:64]))
            self.emergency = bits_value(bits[64:66])
            if message_type == MSG_VOICE and len(bits) == 72:
                self.codec = bits_value(bits[68:72]) & 7
            if message_type == MSG_END:
                self.ended = True
            self._refresh_destination()

    def facch(self, coded, now=0.0):
        if coded is not None and coded.crc_ok:
            self.message(coded.bits, now)

    def _refresh_destination(self):
        if self.kind == KIND_INDIVIDUAL:
            self.destination = f"個別 {self._destination_id}" if self._destination_id else "個別"
        elif self.kind == KIND_GROUP:
            self.destination = ("グループ番号未取得" if self.group is None else
                                "一斉" if self.group == 0 else f"グループ {self.group:02d}")
        elif self.kind is not None:
            self.destination = "宛先種別不明"

    def _name(self, bits, now):
        order = bits[0]
        if order == 0:
            self._name_parts[0] = (_bytes(bits[8:72]), now)
        else:
            self._name_parts[1] = (_bytes(bits[8:40]), bits_value(bits[40:72]), now)
        first, second = self._name_parts.get(0), self._name_parts.get(1)
        if first is None or second is None or abs(first[1] - second[2]) > NAME_HOLD_SECONDS:
            return
        raw = first[0] + second[0]
        if crc32(raw) == second[1]:
            self.name = raw.decode("cp932", errors="replace").rstrip(" \x00")
            self._name_parts.clear()

    # ---------------------------------------------------------- display
    def summary(self) -> str:
        parts = ["TOKUDER", self.source or "発信者未取得"]
        if self.destination:
            parts.append("→ " + self.destination)
        if self.name:
            parts.append(f"「{self.name}」")
        if self.emergency:
            parts.append(EMERGENCY_LABELS[self.emergency])
        text = " ".join(parts)
        while len(text.encode("utf-8")) > 240:   # the display's 256-byte detail field
            text = text[:-1]
        return text
