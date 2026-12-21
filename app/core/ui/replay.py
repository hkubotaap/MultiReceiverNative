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
"""Versioned, bounded display-only replay shared by native and Qt renderers.

Not a replacement for packet/voice recording. This carries sampled UI state,
including displayed text in v2, never commands, IQ or PCM.
"""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import tempfile

import numpy as np

MAGIC = b'T98UI001'
HEADER = struct.Struct('<8sHHIIIdd')
META = struct.Struct('<HH8sd')
# Version 3 = version 2 with 32-byte group labels ("468中継" is 9 bytes in UTF-8).
META3 = struct.Struct('<HH32sd')
VERSIONS = (1, 2, 3)


def meta_struct(version):
    return META3 if version >= 3 else META
CELL = struct.Struct('<BBBBfHH16s')
DETAIL = struct.Struct('<Bd256s256s256s256s')
STAMP = struct.Struct('<d')
MAX_BYTES = 256 * 1024 * 1024
IDLE, OPEN, VOICE, DATA, CONTROL, KEY, UNKNOWN, MUTED = range(8)
DQPSK, PENDING, REPLAYING, MISMATCH, EXCLUDED = range(8, 13)


@dataclass(frozen=True)
class DisplayDetails:
    protocol: str
    audio: str
    secret: str
    sacch: str
    age: float


@dataclass(frozen=True)
class Channel:
    slot: int
    number: int
    group: str
    frequency: float


@dataclass(frozen=True)
class Cell:
    receiving: bool = False
    playing: bool = False
    mode: int = IDLE
    encrypted: bool = False
    crc: float = -1.
    user: int = 65535
    maker: int = 65535
    csm: str = ''
    details: DisplayDetails | None = None


@dataclass(frozen=True)
class Frame:
    seconds: float
    cells: tuple[Cell, ...]
    spectrum: np.ndarray


def cell_from_channel(channel, now, *, wall_now=None, call_stat_verified=True):
    """Read existing ChannelView state without importing any UI framework."""
    sacch = channel.sacch or {}
    receiving = channel.rx_status == 'OPEN'
    playing = bool(channel.playback_active and now - channel.playback_updated_at < 1.5)
    encrypted = sacch.get('CallStat') == 1 or channel.audio_status in ('Key required', 'Replaying from start')
    mode = {
        'Data': DATA, 'DQPSK': DQPSK, 'UNKNOWN': UNKNOWN, 'Playing': VOICE, 'Key required': KEY,
        'CRC muted': MUTED, 'Key mismatch': MISMATCH, 'Excluded': EXCLUDED,
        'Call state pending': PENDING, 'Replaying from start': REPLAYING,
    }.get(channel.audio_status, OPEN)
    if receiving and mode in (UNKNOWN, DQPSK):
        # Original channel_cell classifies RF unknowns before playback status.
        playing = False
        encrypted = False
    elif receiving and channel.protocol_status == 'Sync Burst':
        mode = CONTROL
        if not playing:
            encrypted = False
    if playing and not (receiving and mode in (UNKNOWN, DQPSK)):
        mode = VOICE
    crc = channel.crc_percent
    import time
    from core.crypto.secret_key import format_secret_key
    stat = sacch.get('CallStat', 0)
    stat_text = ('平文' if call_stat_verified else '平文?') if stat == 0 else '秘話' if stat == 1 else str(stat)
    sacch_text = (f"UC {sacch.get('UserCode', 0):03d}  MK {sacch.get('MakerCode', 0):03d}  {stat_text}"
                  if sacch else 'SACCH --')
    details = DisplayDetails(channel.protocol_status, channel.audio_status,
                             f"key={format_secret_key(channel.secret_key).zfill(5)} | {channel.secret_status}",
                             sacch_text, max(0., (time.time() if wall_now is None else wall_now) - channel.last_update))
    return Cell(receiving, playing, mode, encrypted,
                -1. if crc is None else float(crc), sacch.get('UserCode', 65535),
                sacch.get('MakerCode', 65535), channel.csm or '', details)


def frame_from_aggregator(aggregator, channels, seconds, now, *, wall_now=None, call_stat_verified=True,
                          no_spectrum=None, spectrum_needed=True):
    """Sample existing state without Qt, opening IPC ports or owning an SDR.

    ``no_spectrum`` (center Hz, rate) lets the channels show without a spectrum: a frame-delivery
    client gets no IQ, so the spectrum stays flat (MainWindow shows the cards and a note).
    Without ``spectrum_needed`` only the cells are made (the follower of the C++ controller reads their flags)."""
    if not spectrum_needed:
        db, center, rate = None, 0., 0.
    elif aggregator.spectrum is None:
        if no_spectrum is None:
            return None
        import numpy as np
        db, (center, rate) = np.full(4096, -120.), no_spectrum
    else:
        from core.rf.spectrum import decode
        db, center, rate = decode(aggregator.spectrum)
    cells = tuple(cell_from_channel(aggregator.channels[c.slot], now, wall_now=wall_now,
                                    call_stat_verified=call_stat_verified)
                  if c.slot in aggregator.channels else Cell() for c in channels)
    return Frame(seconds, cells, db), center, rate


def _text(value, size):
    data = value.encode('utf-8')
    if len(data) >= size or b'\x00' in data:
        raise ValueError('Display label is too long or contains NUL')
    return data.ljust(size, b'\x00')


def _validate_cell(cell):
    if (not 0 <= cell.mode <= EXCLUDED or not math.isfinite(cell.crc)
            or not (cell.crc == -1 or 0 <= cell.crc <= 100)
            or not 0 <= cell.user <= 65535 or not 0 <= cell.maker <= 65535):
        raise ValueError('Invalid display cell')
    if cell.details is not None and (not math.isfinite(cell.details.age) or cell.details.age < 0):
        raise ValueError('Invalid display age')


def write_trace(path, channels, frames, center, rate, bins=4096, *, version=1):
    """Atomically publish a complete trace, leaving existing files on failure."""
    path = Path(path)
    channels = tuple(channels)
    if (version not in VERSIONS or not 1 <= len(channels) <= 512 or not 16 <= bins <= 65536
            or not math.isfinite(center) or center <= 0 or not math.isfinite(rate) or rate <= 0
            or len({c.slot for c in channels}) != len(channels)):
        raise ValueError('Invalid display trace dimensions')
    metadata = bytearray()
    for c in channels:
        if not 1 <= c.slot <= 65535 or not 1 <= c.number <= 65535 or not math.isfinite(c.frequency) or c.frequency <= 0:
            raise ValueError('Invalid channel metadata')
        meta = meta_struct(version)
        metadata.extend(meta.pack(c.slot, c.number, _text(c.group, meta.size - 12), c.frequency))
    fd, staging = tempfile.mkstemp(prefix=path.name + '.', suffix='.part', dir=path.parent)
    count, previous = 0, -1.
    try:
        with os.fdopen(fd, 'w+b') as f:
            f.write(HEADER.pack(MAGIC, version, len(channels), bins, 0, 0, center, rate))
            f.write(metadata)
            for frame in frames:
                db = np.asarray(frame.spectrum, dtype='<f4')
                if (not math.isfinite(frame.seconds) or frame.seconds < 0 or frame.seconds <= previous
                        or len(frame.cells) != len(channels) or db.shape != (bins,) or not np.all(np.isfinite(db))):
                    raise ValueError('Invalid display frame')
                f.write(STAMP.pack(frame.seconds))
                for cell in frame.cells:
                    _validate_cell(cell)
                    if version == 1 and (cell.mode > MUTED or cell.details is not None):
                        raise ValueError('Extended state requires display version 2')
                    f.write(CELL.pack(bool(cell.receiving), bool(cell.playing), cell.mode, bool(cell.encrypted),
                                      cell.crc, cell.user, cell.maker, _text(cell.csm, 16)))
                    if version >= 2:
                        d = cell.details
                        f.write(DETAIL.pack(d is not None, d.age if d else 0.,
                                            *(_text(getattr(d, field) if d else '', 256)
                                              for field in ('protocol', 'audio', 'secret', 'sacch'))))
                f.write(db.tobytes())
                if f.tell() > MAX_BYTES:
                    raise ValueError('Display trace exceeds 256 MiB')
                previous, count = frame.seconds, count + 1
            if not count:
                raise ValueError('Display trace has no frames')
            f.seek(0)
            f.write(HEADER.pack(MAGIC, version, len(channels), bins, count, 0, center, rate))
        os.replace(staging, path)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)


class Trace:
    def __init__(self, path):
        path = Path(path)
        if not HEADER.size <= path.stat().st_size <= MAX_BYTES:
            raise ValueError('Invalid display trace length')
        self.data = path.read_bytes()
        magic, version, count, self.bins, self.count, reserved, self.center, self.rate = HEADER.unpack_from(self.data)
        self.version = version
        if (magic != MAGIC or version not in VERSIONS or reserved or not 1 <= count <= 512
                or not 16 <= self.bins <= 65536 or not 1 <= self.count
                or not math.isfinite(self.center) or self.center <= 0 or not math.isfinite(self.rate) or self.rate <= 0):
            raise ValueError('Invalid display trace header')
        meta = meta_struct(version)
        self.offset = HEADER.size + count * meta.size
        self.stride = STAMP.size + count * (CELL.size + (DETAIL.size if version >= 2 else 0)) + self.bins * 4
        if len(self.data) != self.offset + self.count * self.stride:
            raise ValueError('Truncated or trailing display trace data')
        def decode(raw):
            if b'\x00' not in raw:
                raise ValueError('Unterminated display label')
            return raw.split(b'\x00', 1)[0].decode('utf-8')
        self.channels = tuple(Channel(slot, number, decode(group), frequency)
                              for slot, number, group, frequency in
                              (meta.unpack_from(self.data, HEADER.size + i * meta.size) for i in range(count)))
        if (len({c.slot for c in self.channels}) != count
                or any(not c.slot or not c.number or not math.isfinite(c.frequency) or c.frequency <= 0 for c in self.channels)):
            raise ValueError('Invalid channel metadata')
        previous = -1.
        for i in range(self.count):
            frame = self.frame(i)
            if not math.isfinite(frame.seconds) or frame.seconds < 0 or frame.seconds <= previous or not np.all(np.isfinite(frame.spectrum)):
                raise ValueError('Invalid display frame')
            previous = frame.seconds

    def frame(self, index):
        if not 0 <= index < self.count:
            raise IndexError(index)
        offset = self.offset + index * self.stride
        seconds = STAMP.unpack_from(self.data, offset)[0]
        cells = []
        offset += STAMP.size
        for _ in self.channels:
            rx, playing, mode, flags, crc, user, maker, csm = CELL.unpack_from(self.data, offset)
            if rx > 1 or playing > 1 or flags > 1 or b'\x00' not in csm:
                raise ValueError('Invalid display flags/string')
            cell = Cell(bool(rx), bool(playing), mode, bool(flags), crc, user, maker, csm.split(b'\x00', 1)[0].decode('utf-8'))
            offset += CELL.size
            if self.version == 1 and mode > MUTED:
                raise ValueError('Extended mode in version 1')
            if self.version >= 2:
                present, age, *texts = DETAIL.unpack_from(self.data, offset)
                if present > 1 or not math.isfinite(age) or age < 0 or any(b'\x00' not in t for t in texts):
                    raise ValueError('Invalid display details')
                decoded = [t.split(b'\x00', 1)[0].decode('utf-8') for t in texts]
                if not present and (age != 0 or any(decoded)):
                    raise ValueError('Unexpected absent display details')
                if present:
                    from dataclasses import replace
                    cell = replace(cell, details=DisplayDetails(*decoded, age))
                offset += DETAIL.size
            _validate_cell(cell)
            cells.append(cell)
        spectrum = np.frombuffer(self.data, dtype='<f4', count=self.bins, offset=offset)
        return Frame(seconds, tuple(cells), spectrum)
