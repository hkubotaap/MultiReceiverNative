# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Receiver-owned RALCWI decoder adapter with immutable, replaceable code tables.

The bundled research synthesis is used as the current backend. This adapter is
the application boundary, not a claim of complete or hardware-verified RALCWI.
Changing a table affects new calls; active calls retain their original snapshot.
"""
from collections import deque
import ctypes
import hashlib
import io
import os
from pathlib import Path
import tempfile
import threading
import zipfile

import numpy as np

from core.audio import ralcwi_codec

LABEL = "RALCWI音声（研究版・実機評価保留）"
# 符合表(v5L): table derived from the RALCWI AI v5L vocoder with partial voicing, shipped inside the ralcwi_v5L
# package (app/vendor/ralcwi_v5L, published with the app; data/ is not). See its .definition.json.
DEFAULT_TABLE_NAME = "ralcwi_v5L_partial_20261118.npz"
MAX_GAP_PACKETS = 25
# 軟判定の訂正: the least reliable checked bits whose flips are tried (2**SOFT_FLIPS candidates per bad packet).
SOFT_FLIPS = 8
# 短く補う: lost or check-failed packets repeated before the rest of the run plays as the radio's silent packet.
SHORT_CONCEAL_PACKETS = 1
_lock = threading.Lock()
_cached = None
_failed = None


def enabled(options=None):
    value = (options or {}).get("ralcwi_decode", True)
    return value if type(value) is bool else True


def correct_errors(options=None):
    """Correct 1-2 bit errors with the table's packet checks (default on since the 2026-11-07 listening).

    2026-11-06: the 96 empirical checks over 192 payload bits give every 1- and 2-bit error pattern its own
    syndrome (no codeword of weight <= 4), so such packets can be repaired instead of concealed. The other
    96 payload bits have no check: their errors stay undetected either way.
    """
    return (options or {}).get("ralcwi_fec", True) is True


def soft_correction(options=None):
    """Soft-decision (Chase) correction on top of ralcwi_fec; opt-in while it is evaluated."""
    options = options or {}
    return options.get("ralcwi_soft_fec", False) is True and correct_errors(options)


def short_conceal(options=None):
    """Repeat at most SHORT_CONCEAL_PACKETS lost/failed packets, then silence (default on since 2026-11-07).

    The test synthesis repeats the last good packet for up to 6 packets (480 ms); with scattered losses a
    held vowel turns into a stutter ("てててて"). The DJ-DP10 itself mutes after a bad packet.
    """
    return (options or {}).get("ralcwi_short_conceal", True) is True


def slot_rules(options=None):
    """Read the radio's packets with the DJ-DP10's per-slot bit masks undone (opt-in, 実機スロット規則).

    The code tables and the test synthesis read all four slots of a packet alike; the radio does not (slot 1's pitch,
    slot 3's level and voicing, small pitch offsets in slots 2 and 3). See core.audio.ralcwi_slot_rules.
    """
    return (options or {}).get("ralcwi_slot_rules", False) is True


def _validate(data):
    """Validate every buffer dimension/index before passing a table to native C."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(info.file_size for info in archive.infolist()) > 128*1024*1024:
            raise ValueError('RALCWI符号表の展開サイズが大きすぎます')
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        table = z['table']
        if table.ndim != 4 or table.shape[:3] != (32, 16, 32) or not 2 <= table.shape[3] <= 64:
            raise ValueError('RALCWI符号表の音色テーブルの寸法が不正です')
        nb = table.shape[3]
        shapes = dict(table=(32, 16, 32, nb), bands_hz=(nb+1,), base_abs_db=(nb,), floor_shape_db=(nb,),
                      pitch_positions=(5, 4), pitch_weights=(5,), level_positions=(5, 4), level_weights=(5,),
                      fine1=(4,), fine2=(4,), voicing_order=(4,), check_matrix=(96, 288), check_parity=(96,),
                      pivots=(95,), base_payload=(36,), quiet_payload=(36,), edit_groups=(14, 4), edit_bits=(14, 288),
                      group_A=(5, 4), base_A=(5,), group_R=(4, 4), base_R=(4,), group_Q=(5, 4), base_Q=(5,))
        floats = {'table', 'bands_hz', 'base_abs_db', 'floor_shape_db'}
        for key, shape in shapes.items():
            a = z[key]
            if a.shape != shape or a.dtype.kind not in ('i', 'u', 'f') or not np.isfinite(a).all():
                raise ValueError(f'RALCWI符号表の {key} が不正です')
            if key not in floats and a.dtype.kind not in ('i', 'u'):
                raise ValueError(f'RALCWI符号表の {key} は整数が必要です')
            if key in floats and key != 'bands_hz' and np.any((a < -240) | (a > 120)):
                raise ValueError(f'RALCWI符号表の {key} の振幅が範囲外です')
            if key.endswith('_positions') or key in ('fine1', 'fine2', 'voicing_order', 'pivots', 'edit_groups') or key.startswith('group_'):
                if np.any((a < 0) | (a >= 288)):
                    raise ValueError(f'RALCWI符号表の {key} が範囲外です')
            elif key in ('base_payload', 'quiet_payload'):
                if np.any((a < 0) | (a > 255)):
                    raise ValueError(f'RALCWI符号表の {key} が範囲外です')
            elif (key.startswith('base_') and key not in floats) or key in ('check_matrix', 'check_parity', 'edit_bits'):
                if np.any((a < 0) | (a > 1)):
                    raise ValueError(f'RALCWI符号表の {key} は0/1が必要です')
        edges = z['bands_hz']
        if edges[0] <= 0 or edges[-1] > 4000 or not np.all(np.diff(edges) > 0):
            raise ValueError('RALCWI符号表の帯域が不正です')
        for key in ('pitch_weights', 'level_weights'):
            if set(map(int, z[key])) != {1, 2, 4, 8, 16}:
                raise ValueError(f'RALCWI符号表の {key} が不正です')
        if len(np.unique(z['pivots'])) != 95:
            raise ValueError('RALCWI符号表の検査位置が重複しています')


class _Table:
    def __init__(self, module, path, data, signature):
        _validate(data)
        self.signature = signature
        self.source = str(path)
        self.sha256 = hashlib.sha256(data).hexdigest()
        self.temporary = tempfile.TemporaryDirectory(prefix='std-t98-ralcwi-table-')
        snapshot = Path(self.temporary.name)/'table.npz'
        snapshot.write_bytes(data)
        self.model = module.Model(snapshot)
        self.native = None
        self.fast = None
        if module.backend() == 'c':
            from importlib import import_module
            self.fast = import_module(module.__name__+'.fast')
            fast = self.fast
            free_model = fast._load().ralcwi_model_free
            free_model.argtypes = [ctypes.c_void_p]
            class NativeModel(fast._CModel):
                def __init__(self, model):
                    self._free = free_model
                    super().__init__(model)

                def __del__(self):
                    if getattr(self, 'handle', None):
                        self._free(self.handle)
                        self.handle = None
            self.native = NativeModel(self.model)

    def corrector(self):
        """{syndrome bytes: bit positions} for every 1- and 2-bit error pattern whose syndrome is unique."""
        if getattr(self, '_corrector', None) is None:
            matrix = np.asarray(self.model.matrix, np.int64) % 2
            covered = [int(j) for j in np.flatnonzero(matrix.any(0))]
            column = {j: int.from_bytes(np.packbits(matrix[:, j].astype(np.uint8)).tobytes(), 'big') for j in covered}
            table, seen = {}, {}
            patterns = [(j,) for j in covered] + [(a, b) for i, a in enumerate(covered) for b in covered[i+1:]]
            for pattern in patterns:
                key = column[pattern[0]] ^ (column[pattern[1]] if len(pattern) > 1 else 0)
                seen[key] = seen.get(key, 0) + 1
                table.setdefault(key, pattern)
            self._matrix = matrix
            self._parity = np.asarray(self.model.parity, np.int64)
            self._corrector = {key: pattern for key, pattern in table.items() if seen[key] == 1 and key}
        return self._corrector

    def correct_soft(self, payload, soft, flips=SOFT_FLIPS):
        """Chase decoding: (payload, corrected bit count) using the payload's 288 soft values.

        ``soft`` follows the payload bit order, positive = bit 0, magnitude = reliability (frame_layout).
        The ``flips`` least reliable checked bits are flipped in every combination; each trial goes through
        the 1-2 bit corrector, and of the trials that satisfy every check the one whose changed bits are the
        least reliable in total wins. Without a passing trial the payload is returned unchanged.
        """
        table = self.corrector()
        soft = np.asarray(soft, np.float64)
        bits = self.model.bits(payload)
        if soft.shape != bits.shape:
            return self.correct(payload)
        if not getattr(self, '_column_keys', None):
            self._covered = np.flatnonzero(self._matrix.any(0))
            self._column_keys = {int(j): int.from_bytes(np.packbits(self._matrix[:, j].astype(np.uint8)).tobytes(), 'big')
                                 for j in self._covered}
        syndrome = (self._matrix @ bits + self._parity) % 2
        if not syndrome.any():
            return payload, 0
        start = int.from_bytes(np.packbits(syndrome.astype(np.uint8)).tobytes(), 'big')
        # A soft value that contradicts the hard bit is no evidence for that bit.
        reliability = np.where((soft < 0) == (bits == 1), np.abs(soft), 0.)
        candidates = [int(j) for j in self._covered[np.argsort(reliability[self._covered], kind='stable')[:flips]]]
        best = None
        for mask in range(1 << len(candidates)):
            key, flipped = start, set()
            for i, j in enumerate(candidates):
                if mask >> i & 1:
                    key ^= self._column_keys[j]
                    flipped.add(j)
            if key:
                pattern = table.get(key)
                if pattern is None:
                    continue
                flipped ^= set(pattern)
            cost = float(reliability[list(flipped)].sum()) if flipped else 0.
            if flipped and (best is None or cost < best[0]):
                best = (cost, flipped)
        if best is None:
            return payload, 0
        fixed = bits.copy()
        fixed[sorted(best[1])] ^= 1
        return np.packbits(fixed.astype(np.uint8)).tobytes(), len(best[1])

    def correct(self, payload):
        """(payload, corrected bit count): the payload itself when it passes or cannot be repaired."""
        table = self.corrector()
        bits = self.model.bits(payload)
        syndrome = (self._matrix @ bits + self._parity) % 2
        if not syndrome.any():
            return payload, 0
        pattern = table.get(int.from_bytes(np.packbits(syndrome.astype(np.uint8)).tobytes(), 'big'))
        if pattern is None:
            return payload, 0
        fixed = bits.copy()
        fixed[list(pattern)] ^= 1
        return np.packbits(fixed.astype(np.uint8)).tobytes(), len(pattern)

    def synth(self):
        if self.native is None:
            from importlib import import_module
            reference = import_module(type(self.model).__module__.rsplit('.', 1)[0]+'.synth')
            return reference.CallSynth(m=self.model)
        fast = self.fast
        class NativeSynth(fast.CallSynth):
            def __init__(self, model):
                self.lib, self.model = fast._load(), model
                self.handle = self.lib.ralcwi_synth_create(model.handle, 0, 0.)
                if not self.handle:
                    raise MemoryError('RALCWI音声エンジンを初期化できません')
        return NativeSynth(self.native)


def _table(options=None):
    global _cached, _failed
    module = ralcwi_codec.require_playback()   # ralcwi_v5L fork: partial voicing
    selected = (options or {}).get('ralcwi_model_path') or os.environ.get('STD_T98_RALCWI_MODEL')
    path = Path(selected).expanduser() if selected else Path(module.__file__).with_name(DEFAULT_TABLE_NAME)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[3]/path
    path = path.resolve()
    with _lock:
        st = path.stat()
        signature = (str(path), st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino, module.backend())
        if _failed is not None and _failed[0] == signature:
            raise ValueError(_failed[1])
        if _cached is None or _cached.signature != signature:
            if st.st_size > 64*1024*1024:
                raise ValueError('RALCWI符号表が大きすぎます')
            try:
                candidate = _Table(module, path, path.read_bytes(), signature)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, EOFError, zipfile.BadZipFile) as exc:
                _failed = signature, str(exc)
                raise ValueError(f'RALCWI符号表を読み込めません: {exc}') from exc
            _cached = candidate  # A failed replacement cannot change an active call.
            _failed = None
        return _cached


class IndependentRalcwi:
    """One call: 36-byte bursts -> owned 8kHz int16 PCM, with 80ms look-ahead."""
    def __init__(self, options=None):
        self.table = _table(options)
        self.decoder = self.table.synth()
        self.fec = correct_errors(options)
        self.soft_fec = soft_correction(options)
        self.short_conceal = short_conceal(options)
        self.slot_rules = None
        if slot_rules(options):
            from core.audio.ralcwi_slot_rules import SlotRules
            self.slot_rules = SlotRules(self.table.model)
        if self.fec:
            self.table.corrector()
        self._actions = deque()
        self.last_actions = []
        self.received = 0
        self.last_valid = False
        self.packet_actions = []
        self.corrected = 0              # packets repaired by correct_errors
        self.corrected_bits = 0
        self.silenced_lost = 0          # lost / check-failed packets played as silence by short_conceal
        self.silenced_failed = 0
        self._bad_run = 0

    @property
    def pending(self):
        return bool(self.decoder.pending)

    @property
    def metadata(self):
        stats = dict(self.decoder.stats)
        # Silent packets fed in place of lost/failed ones are not received valid packets.
        stats['valid'] -= self.silenced_lost + self.silenced_failed
        stats['packets'] -= self.silenced_lost
        stats['lost'] += self.silenced_lost
        return dict(codec='ralcwi', backend='c' if self.table.native is not None else 'python',
                    model_path=self.table.source, model_sha256=self.table.sha256,
                    compatible_speech_decoder=False, hardware_evaluation='on_hold',
                    label=LABEL, pcm_actions=self.last_actions, **stats,
                    corrected=self.corrected, corrected_bits=self.corrected_bits,
                    silenced=self.silenced_lost + self.silenced_failed)

    def _output(self, pcm):
        self.last_actions = [self._actions.popleft() for _ in range(len(pcm)//160)]
        return pcm

    def feed(self, payload, missed=0, soft=None):
        """``soft``: the payload's 288 soft values (or None); used with the soft-decision option."""
        if type(missed) is not int or missed < 0:
            raise ValueError('RALCWIの欠落情報が不正です')
        if payload is not None and len(payload) != 36:
            raise ValueError('RALCWIペイロードは36バイト必要です')
        missed = min(missed, MAX_GAP_PACKETS) if self.received else 0
        if self.fec and payload is not None:
            payload, bits = (self.table.correct_soft(payload, soft) if self.soft_fec and soft is not None
                             else self.table.correct(payload))
            self.corrected += bits > 0
            self.corrected_bits += bits
        if self.slot_rules is not None and payload is not None:
            payload = self.slot_rules.to_uniform(payload)
        self.last_valid = payload is not None and self.table.model.check_ok(self.table.model.bits(payload))
        self.packet_actions = ['RESEARCH_VOICE' if self.last_valid else 'CONCEALED']*4
        self._actions.extend(['CONCEALED']*(missed*4))
        self._actions.extend(self.packet_actions)
        if self.short_conceal:
            pcm = self._feed_short(payload, missed)
        else:
            pcm = self.decoder.feed(payload, missed)
        self.received += 1
        return self._output(pcm)

    def _feed_short(self, payload, missed):
        """Feed one slot at a time; past SHORT_CONCEAL_PACKETS bad slots, feed the radio's silent packet."""
        out = []
        for slot in [None]*missed + [payload]:
            good = slot is not None and slot is payload and self.last_valid
            if good:
                self._bad_run = 0
            else:
                self._bad_run += 1
                if self._bad_run > SHORT_CONCEAL_PACKETS:
                    if slot is None:
                        self.silenced_lost += 1
                    else:
                        self.silenced_failed += 1
                    slot = self.table.model.quiet_payload
            out.append(self.decoder.feed(slot, 0))
        return np.concatenate(out)

    def finish(self):
        return self._output(self.decoder.finish())
