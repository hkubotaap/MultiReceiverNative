# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""通話の頭の同期バースト探し (sync-burst lookback).

A call's only sync burst (F=0, its PICH carries the CSM) comes ~80 ms after the
carrier, as the first frame. The Gardner symbol sync has drifted on noise by
then and often locks a few frames later, so the sync word does not match and
the CSM is lost while every later voice frame decodes (IQ capture 2026-10-23:
4/4 sync bursts in the air, 2/4 through the receiver chain).

When a channel's first frame of a call arrives, the matched-filter output
(the symbol sync's input, kept by the C channel bank for the last second) is
searched again with the timing brute-forced over SEARCH_PHASES sampling
phases and the level/DC taken from the sync word itself, so neither the
timing loop nor the DC blocker has to have settled. Only a frame that is a
sync burst (RICH F=0, parity OK) with a passing PICH CRC12 and an all-decimal
CSM is returned.

The sync-word fit is loose (weak stations: errors 13-21 per frame) because
the CRC decides; the many candidates that loosens it to cost one cheap RICH
check each, and only F=0 ones reach the PICH Viterbi decoder.
"""
import ctypes

import numpy as np

from core.pipeline.stall_probe import timed
from core.protocol.dewhiten import WHITENING_SIGNS, dewhiten, dewhiten_soft
from core.protocol.frame_layout import parse_frame_symbols, quantize_float_symbols, soft_bit_values, split_soft_bits
from core.protocol.pich import decode_sync_pich
from core.protocol.rich import decode_rich

SYNC_WORD = np.array([-3.0, +1.0, -3.0, +3.0, -3.0, -3.0, +3.0, +3.0, -1.0, +3.0], dtype=np.float32)
FRAME = 192
SEARCH_PHASES = 32
# Sync-word fit after removing its own DC and gain, as a share of the word's
# energy. 0.08 (the weak-demod correlator's) missed weak stations' bursts that
# decode at a fit of 9-14 (2026-10-23 capture, 351.35625 MHz).
FIT_RATIO = 0.3
GAIN_RANGE = (0.4, 1.8)
# Sampling phases tried per position (best fit first): at a weak station the
# best-fitting phase is not always the one whose PICH decodes.
PHASES_PER_POSITION = 3
# PICH decodes per search at most (~0.3 ms each).
MAX_PICH_DECODES = 96


def _sync_fits(symbols):
    """(positions, dc, gain, normalized fit) of sync-word candidates in one symbol row."""
    if len(symbols) < FRAME:
        return np.empty(0, dtype=np.int64), None, None, None
    windows = np.lib.stride_tricks.sliding_window_view(symbols[:len(symbols) - FRAME + len(SYNC_WORD)],
                                                       len(SYNC_WORD))
    energy = float(SYNC_WORD @ SYNC_WORD)
    dc = windows.mean(axis=1)                  # the sync word sums to zero
    centred = windows - dc[:, None]
    gain = centred @ SYNC_WORD / energy
    with np.errstate(divide="ignore", invalid="ignore"):
        fit = np.sum((centred - gain[:, None] * SYNC_WORD) ** 2, axis=1) / (gain * gain)
    ok = (gain >= GAIN_RANGE[0]) & (gain <= GAIN_RANGE[1]) & (fit <= energy * FIT_RATIO)
    positions = np.flatnonzero(ok)
    return positions, dc[positions], gain[positions], fit[positions]


# RICH is symbols 10..17; after dewhitening its decoded bit i is 1 where that symbol is negative.
# quantize_float_symbols gives a negative symbol for a value <= 0 and 0 (bit 0) for NaN.
_RICH = slice(10, 18)
_RICH_FLIP = np.asarray(WHITENING_SIGNS[:8] < 0)


def _rich_says_sync_burst(frame):
    """decode_rich(...)'s F == 0 and Parity_OK from the eight RICH values alone (no bit string)."""
    values = np.asarray(frame[_RICH], dtype=np.float32)
    bits = ((values <= 0.0) ^ _RICH_FLIP) & ~np.isnan(values)
    return not bits[0] and int(np.count_nonzero(bits[:7])) % 2 == int(bits[7])


def _sync_burst_rich(frame):
    """(fields, rich) when ``frame``'s RICH says sync burst (F=0) with good parity, else None."""
    if len(frame) == FRAME and not _rich_says_sync_burst(frame):
        return None             # what the full decode below says for this RICH, ~15x cheaper
    fields = parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))
    try:
        rich = decode_rich(fields["RICH"])
    except Exception:
        return None
    if rich.get("F") != 0 or not rich.get("Parity_OK"):
        return None
    return fields, rich


def _plausible_csm(pich):
    """A received CSM is a decimal number; a noise frame passing CRC12 by chance
    (1/4096 a try) mostly shows hex digits."""
    csm = str(pich.get("CSM") or "")
    return bool(csm) and csm.isdigit()


@timed("rf.lb_decode")
def decode_sync_burst(frame):
    """(rich, pich) when ``frame`` (192 symbols at +-1/+-3) is a sync burst with a good PICH, else None."""
    found = _sync_burst_rich(frame)
    if found is None:
        return None
    fields, rich = found
    soft = split_soft_bits(soft_bit_values(dewhiten_soft(np.asarray(frame, dtype=np.float32))))
    pich = decode_sync_pich(fields, soft)
    if not pich.get("CRC_OK") or not _plausible_csm(pich):
        return None
    return rich, pich


def _numpy_candidates(x, span, sps):
    """Every sync-word candidate of every sampling phase, in (phase, position) order.

    The reference version; the live receiver uses _native_candidates (about 10x faster)."""
    candidates = []
    for phase in np.arange(SEARCH_PHASES) * (sps / SEARCH_PHASES):
        count = int((span - phase) / sps)
        index = phase + np.arange(count) * sps
        symbols = np.interp(index, np.arange(len(x)), x)
        positions, dc, gain, fit = _sync_fits(symbols)
        for k in range(len(positions)):
            candidates.append((float(fit[k]), float(phase), int(positions[k]), float(dc[k]), float(gain[k]),
                               symbols))
    return candidates


_NATIVE = []


def _native_library():
    """chanbank.dll when it has sl_candidates (core/rf/chanbank/sync_lookback.c), else None."""
    if not _NATIVE:
        try:
            from core.rf.native import load_library
            lib = load_library()
            _NATIVE.append(lib if hasattr(lib, "sl_candidates") else None)
        except OSError:
            _NATIVE.append(None)
    return _NATIVE[0]


def _native_candidates(x, span, sps):
    """_numpy_candidates in C, or None without the library.

    Same candidates in the same order; fit, gain and DC agree to ~1e-15 (NumPy takes the
    gain's dot product through BLAS), so only a candidate on the exact edge of the fit or
    gain limit could differ."""
    lib = _native_library()
    if lib is None:
        return None
    x = np.ascontiguousarray(x, dtype=np.float64)
    stride = max(int(span / sps), 0)
    rows = np.empty((SEARCH_PHASES, max(stride, 1)), dtype=np.float64)
    counts = np.zeros(SEARCH_PHASES, dtype=np.int32)
    cap = 2048
    double_p = ctypes.POINTER(ctypes.c_double)
    int_p = ctypes.POINTER(ctypes.c_int)
    while True:
        phase_at = np.empty(cap, dtype=np.int32)
        position = np.empty(cap, dtype=np.int32)
        dc = np.empty(cap)
        gain = np.empty(cap)
        fit = np.empty(cap)
        total = lib.sl_candidates(
            x.ctypes.data_as(double_p), len(x), int(span), float(sps), SEARCH_PHASES,
            rows.ctypes.data_as(double_p), rows.shape[1], counts.ctypes.data_as(int_p),
            _fit_limit(), GAIN_RANGE[0], GAIN_RANGE[1], cap,
            phase_at.ctypes.data_as(int_p), position.ctypes.data_as(int_p),
            dc.ctypes.data_as(double_p), gain.ctypes.data_as(double_p), fit.ctypes.data_as(double_p))
        if total <= cap:
            break
        cap = total
    phases = np.arange(SEARCH_PHASES) * (sps / SEARCH_PHASES)
    views = [rows[i, :counts[i]] for i in range(SEARCH_PHASES)]
    return [(f, float(phases[i]), p, d, g, views[i]) for f, i, p, d, g in
            zip(fit[:total].tolist(), phase_at[:total].tolist(), position[:total].tolist(),
                dc[:total].tolist(), gain[:total].tolist())]


def _fit_limit():
    """The sync-word fit above which a candidate is dropped (as _sync_fits)."""
    return float(SYNC_WORD @ SYNC_WORD) * FIT_RATIO


@timed("rf.lb_find")
def find_sync_burst(samples, sps, symbol_gain=1.0, diagnostics=None):
    """Search filtered discriminator samples for a sync burst.

    samples: the matched-filter output (symbol sync input), oldest first.
    sps: samples per symbol. symbol_gain: what the receiver multiplies the
    symbols by before the sync correlator (its post-sync gain).
    diagnostics: a dict filled with what the search saw (see _note_best).
    Returns (frame symbols normalized to +-1/+-3, start sample, rich, pich) or None.
    """
    x = np.asarray(samples, dtype=np.float64) * float(symbol_gain)
    span = len(x) - 1 - 8
    if span <= FRAME * sps:
        return None
    candidates = _native_candidates(x, span, sps)   # (fit, phase, position, dc, gain, symbols)
    if candidates is None:
        candidates = _numpy_candidates(x, span, sps)
    candidates.sort(key=lambda c: c[0])
    per_position = {}   # start // sps -> phases tried there (neighbouring phases of one word)
    decodes = 0
    for fit, phase, position, dc, gain, symbols in candidates:
        start = int(round(phase + position * sps))
        key = int(start // sps)
        if sum(per_position.get(key + d, 0) for d in (-1, 0, 1)) >= PHASES_PER_POSITION:
            continue
        per_position[key] = per_position.get(key, 0) + 1
        frame = ((symbols[position:position + FRAME] - dc) / gain).astype(np.float32)
        found = _sync_burst_rich(frame)
        if found is None:
            continue
        decodes += 1
        decoded = decode_sync_burst(frame)
        if decoded is not None:
            return frame, start, decoded[0], decoded[1]
        if diagnostics is not None:
            _note_best(diagnostics, found, frame, fit, start / (sps * BAUD), len(x) / (sps * BAUD))
        if decodes >= MAX_PICH_DECODES:
            break
    return _extrapolated_burst(candidates, sps, len(x), diagnostics)


BAUD = 2400.0

# 音声から逆算した同期バースト: a sync burst sent while the radio's output is still
# rising (2026-10-24: the slot 6-8 dB below the call, over up to 0.25 s) is often not
# even a recognisable sync word, but it sits whole slots before the call's voice
# frames, which share its timing. From the latest clean voice frame (sync-word fit
# below EXTRAPOLATE_FIT) the search steps back slot by slot past readable voice
# frames and decodes the first other slot as a sync burst (same checks: CRC, decimal
# CSM, the reserve-bit gate; a reserve-assumed result must also beat the CSMs
# differing in its last two digits). On 1660 saved failures: 52 CSMs, 37 of 43
# distinct ones already seen on their channel and the rest members of fleets there.
EXTRAPOLATE_FIT = 6.0
EXTRAPOLATE_ANCHORS = 12
EXTRAPOLATE_SLOTS = 12
# what a slot found this way counts as for BurstCombiner (kept: below COMBINE_MAX_FIT)
EXTRAPOLATED_FIT = 10.0
# A slot is skipped as voice outright with a voice RICH and a sync word this close; a
# voice-RICH slot with a worse sync word is first tried as a sync burst (a garbled
# burst's RICH reads as voice by chance, 1 in 4), then passed as voice if it fails.
VOICE_SLOT_FIT = 12.0


@timed("rf.lb_extrap")
def _extrapolated_burst(candidates, sps, length, diagnostics):
    """(synthesized burst, start sample, rich, pich) of the sync burst slot before the call's
    voice, or None (then the slot, if any, goes to ``diagnostics`` for the combiner)."""
    clean = sorted((c for c in candidates if c[0] < EXTRAPOLATE_FIT),
                   key=lambda c: c[1] + c[2] * sps, reverse=True)
    anchor = None
    for fit, phase, position, dc, gain, symbols in clean[:EXTRAPOLATE_ANCHORS]:
        frame = ((symbols[position:position + FRAME] - dc) / gain).astype(np.float32)
        try:
            rich = decode_rich(parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))["RICH"])
        except Exception:
            continue
        if rich.get("F") == 1 and rich.get("Parity_OK") and rich.get("M") != 0:
            anchor = (phase, position, dc, gain, symbols)
            break
    if anchor is None:
        return None
    phase, position, dc, gain, symbols = anchor
    for slots in range(1, EXTRAPOLATE_SLOTS + 1):
        at = position - slots * FRAME
        if at < 0:
            return None
        frame = ((symbols[at:at + FRAME] - dc) / gain).astype(np.float32)
        fields = parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))
        try:
            rich = decode_rich(fields["RICH"])
        except Exception:
            rich = {}
        voice_rich = rich.get("F") == 1 and rich.get("Parity_OK")
        if voice_rich and float(np.sum((frame[:10] - SYNC_WORD) ** 2)) < VOICE_SLOT_FIT:
            continue                                  # still the call's voice
        soft = split_soft_bits(soft_bit_values(dewhiten_soft(frame)))
        pich = decode_sync_pich(fields, soft)
        start = int(round(phase + at * sps))
        if pich.get("CRC_OK") and _plausible_csm(pich) and (
                not pich.get("ReserveAssumed") or _beats_neighbours(soft["TCH1"], str(pich["CSM"]))):
            pich = dict(pich, Extrapolated=slots)
            burst = synth_sync_burst(frame, str(pich["CSM"]))
            return burst, start, {"F": 0, "M": 4, "Parity_OK": True}, pich
        if voice_rich:
            continue                                  # a weak voice frame after all: further back
        if diagnostics is not None and "tch1_soft" not in diagnostics:
            diagnostics.update(fit=EXTRAPOLATED_FIT, before_end_s=round((length - start) / (sps * BAUD), 2),
                               csm=pich.get("CSM"), reserve_zeros=str(pich.get("Reserve", "")).count("0"),
                               tch2=None, frame=frame, tch1_soft=np.asarray(soft["TCH1"], dtype=np.float64),
                               extrapolated=slots)
        return None
    return None


ODD_BURST_MAX_FIT = 5.0


def _bits_hex(bits):
    return f"{int(bits, 2):0{(len(bits) + 3) // 4}x}"


def _note_best(diagnostics, found, frame, fit, at_s, length_s):
    """頭探しの診断: the best-fitting sync-burst-like (F=0, M=4) candidate that did not
    decode: its fit, when (s before the window end), the plain PICH CSM and how
    many reserve bits / TCH2 bits look like a real sync burst."""
    fields, rich = found
    diagnostics["candidates"] = diagnostics.get("candidates", 0) + 1
    if rich.get("M") != 4 or "fit" in diagnostics:
        return
    soft = split_soft_bits(soft_bit_values(dewhiten_soft(np.asarray(frame, dtype=np.float32))))
    # What BurstCombiner needs; the rest only for the diagnostics log ("verbose").
    diagnostics.update(fit=round(float(fit), 1), before_end_s=round(length_s - at_s, 2),
                       frame=np.asarray(frame, dtype=np.float32), tch1_soft=np.asarray(soft["TCH1"], dtype=np.float64))
    if not diagnostics.get("verbose", True):
        return
    from core.protocol.pich import decode_pich, sync_tch2_match
    pich = decode_pich(fields["TCH1"], soft.get("TCH1"))
    diagnostics.update(csm=pich.get("CSM"), reserve_zeros=str(pich.get("Reserve", "")).count("0"),
                       tch2=round(sync_tch2_match(fields["TCH2"]), 2))
    if fit <= ODD_BURST_MAX_FIT:
        # A clean sync burst whose PICH does not decode at all (2026-10-24 ch44 11:48:17:
        # +26 dB, fit 2.4, SACCH OK, PICH 17 corrections): keep its bits to compare such
        # bursts later (another coding, or scrambled).
        from core.protocol.sacch import decode_sacch
        sacch = decode_sacch(fields["SACCH"], soft.get("SACCH"))
        diagnostics.update(odd_tch1=_bits_hex(fields["TCH1"]), odd_tch2=_bits_hex(fields["TCH2"]),
                           odd_user=sacch.get("UserCode") if sacch.get("CRC_OK") else None,
                           odd_pich_errors=pich.get("BitErrors"))


# ---- 同期バーストの重ね合わせ (combining failed bursts of one channel) -------------
#
# A radio's sync burst is the same every transmission (its CSM, reserve bits 0), so
# the PICH soft values of bursts too weak to decode alone add up to a stronger one
# (+3 dB for two, +6 dB for four). The weak ones are mostly sent while the radio's
# output is still ramping up (2026-10-24: sync-burst slot 6-8 dB below the call).
# The new burst is summed with the 1..COMBINE_MAX_BURSTS kept bursts most like it.
# Several radios share a channel, often fleets with consecutive CSMs (3T CH50:
# 201530001/2/5/7), so a result is kept only when
#   - every summed burst alone agrees with its codeword (COMBINE_AGREE of the 144
#     coded bits; noise ~0.5),
#   - the new burst agrees with it more than with any other CSM known on the channel,
#   - and more than with every CSM differing in the last two digits (a fleet member
#     not seen yet); a burst that cannot tell them apart is not labelled.
COMBINE_AGREE = 0.70
COMBINE_MAX_BURSTS = 4
COMBINE_KEEP = 12            # failed bursts kept per channel
COMBINE_MAX_AGE_S = 1800.0
COMBINE_MAX_FIT = 16.0       # sync-word fit of a burst worth keeping


def _csm_message(csm):
    """The 80 PICH message bits of a CSM with the reserve bits 0."""
    return [int(bit) for digit in csm for bit in format(int(digit, 16), "04b")] + [0] * 44


_CODES = {}


def _csm_code(csm):
    """The 144 coded PICH bits of a CSM (reserve 0) as booleans 'bit is 0', cached."""
    code = _CODES.get(csm)
    if code is None:
        from core.protocol.pich import encode_coded_tch
        code = np.frombuffer(encode_coded_tch(_csm_message(csm)).encode(), dtype=np.uint8) == ord("0")
        if len(_CODES) > 20000:
            _CODES.clear()
        _CODES[csm] = code
    return code


def codeword_agreement(soft, message_bits):
    """Share of the 144 coded PICH bits whose soft sign matches message_bits' codeword."""
    from core.protocol.pich import encode_coded_tch

    code = np.frombuffer(encode_coded_tch(message_bits).encode(), dtype=np.uint8) == ord("0")
    return float(np.mean((np.asarray(soft) > 0) == code))


def csm_agreement(soft, csm):
    return float(np.mean((np.asarray(soft) > 0) == _csm_code(csm)))


def _beats_neighbours(soft, csm):
    """True when ``soft`` agrees with ``csm`` more than with every CSM differing only in
    its last two digits."""
    mine = csm_agreement(soft, csm)
    head = csm[:-2]
    return all(csm_agreement(soft, head + f"{k:02d}") < mine for k in range(100) if head + f"{k:02d}" != csm)


@timed("rf.lb_listdec")
def _list_decode_soft(soft):
    """(CSM, message bits) of the best reserve-zero CRC-passing decimal path, or None."""
    from core.protocol.pich import PICH_RESERVE_BITS, SYNC_LIST_PATHS, TCH_CODED_ORDER, crc12_check
    from core.protocol.viterbi import list_decode

    values = [0.0 if index is None else float(soft[index]) for index in TCH_CODED_ORDER]
    for _cost, bits in list_decode(values, 96, 92, PICH_RESERVE_BITS, SYNC_LIST_PATHS):
        msg = bits[:80]
        csm = "".join(f"{int(''.join(map(str, msg[i * 4:i * 4 + 4])), 2):X}" for i in range(9))
        if crc12_check(msg, bits[80:92])[0] and csm.isdigit():
            return csm, msg
    return None


class BurstCombiner:
    """Per channel: the recent failed sync bursts, and the CSMs decoded there."""

    def __init__(self):
        self.failed = {}   # channel -> [(monotonic s, tch1 soft)]
        self.known = {}    # channel -> {csm: monotonic s last seen}

    def learn(self, channel, csm, now):
        if csm and str(csm).isdigit():
            self.known.setdefault(channel, {})[str(csm)] = now

    @timed("rf.lb_combine")
    def combine(self, channel, soft, fit, now):
        """CSM (str) when ``soft`` (a failed burst's TCH1 soft bits) plus kept ones decodes, else None.

        The burst is kept for the next ones either way (if its sync word fit well enough).
        """
        soft = np.asarray(soft, dtype=np.float64)
        kept = [(t, s) for t, s in self.failed.get(channel, []) if now - t <= COMBINE_MAX_AGE_S]
        others = [c for c, t in self.known.get(channel, {}).items() if now - t <= 6 * 3600]
        signs = soft > 0
        similar = sorted((s for _t, s in kept), key=lambda s: -float(np.mean((s > 0) == signs)))
        result = None
        for count in range(1, min(COMBINE_MAX_BURSTS, len(similar)) + 1):
            parts = similar[:count]
            decoded = _list_decode_soft(soft + np.sum(parts, axis=0))
            if decoded is None:
                continue
            csm = decoded[0]
            mine = csm_agreement(soft, csm)
            if mine < COMBINE_AGREE or any(csm_agreement(part, csm) < COMBINE_AGREE for part in parts):
                continue
            if any(csm_agreement(soft, other) >= mine for other in others if other != csm):
                continue
            if not _beats_neighbours(soft, csm):
                continue
            result = csm
            break
        # Every kept burst stays (one radio's bursts keep helping its next ones), and
        # this one joins them.
        if fit <= COMBINE_MAX_FIT:
            kept.append((now, soft))
        self.failed[channel] = kept[-COMBINE_KEEP:]
        if result is not None:
            self.learn(channel, result, now)
        return result


# RICH of a sync burst: F=0, Res 0 0, M=4 (100), D=0, parity 1, each bit sent twice
SYNC_BURST_RICH = "0000001100000011"


def synth_sync_burst(frame, csm):
    """``frame`` (a received sync burst, +-1/+-3) with its PICH replaced by ``csm``'s clean code
    and a clean sync word and RICH (F=0, M=4), so the protocol service decodes the result
    (combined, or a slot found from the voice) like any received burst."""
    from core.protocol.frame_layout import FRAME_STRUCTURE, symbols_to_binary_string
    from core.protocol.pich import encode_coded_tch

    bits = symbols_to_binary_string(dewhiten(quantize_float_symbols(frame)))
    fields, at = {}, 0
    for name, length in FRAME_STRUCTURE:
        fields[name] = bits[at:at + length]
        at += length
    fields["TCH1"] = encode_coded_tch(_csm_message(csm))
    fields["SW"] = "".join({1: "00", 3: "01", -1: "10", -3: "11"}[int(v)] for v in SYNC_WORD)
    fields["RICH"] = SYNC_BURST_RICH
    joined = "".join(fields[name] for name, _length in FRAME_STRUCTURE)
    to_symbol = {"00": 1, "01": 3, "10": -1, "11": -3}
    symbols = np.array([to_symbol[joined[i:i + 2]] for i in range(0, len(joined), 2)], dtype=np.int8)
    return dewhiten(symbols).astype(np.float32)
