# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""両方式で復調 / フレームの切り出し直し: keep the best of a FRAME_FLAG_DUAL packet's candidates.

The RF backend (core/rf/dual_demod.py) sends a frame slot read by both the
standard and the weak-station demodulator as one packet with both 192-symbol
candidates. The better one is the one that decodes: RICH parity, then the
control CRC (SACCH in a traffic frame, PICH in a sync burst), then the fewest
corrected bits (SACCH plus, for AMBE, the four C0 Golay words). On 24 captures
this beat either chain alone at every signal level
(diagnostics/weak_demod_ambe_ber_20261030). Ties keep the standard candidate.

A RALCWI traffic frame has no Golay words, and its SACCH survives the bit errors
the weak chain makes on strong signals (mostly ±1/±3 decisions), so it is judged
by the RALCWI packet checks first: on 2026-11-06 DCR-PTT test calls, choosing by
SACCH alone kept 38-46 % valid packets against 84-97 % with the standard chain.
"""
from collections import Counter
from dataclasses import replace

import numpy as np

from core.audio.ambe_adapter import fec_demod_with_errors
from core.protocol.dewhiten import dewhiten, dewhiten_soft
from core.protocol.frame_layout import (decode_soft_symbols, parse_frame_symbols, quantize_float_symbols,
                                        soft_bit_values, split_soft_bits)
from core.protocol.pich import decode_sync_pich
from core.protocol.rich import decode_rich
from core.protocol.sacch_known import decode_sacch_known
from core.protocol.tch import block_strings_to_payloads_3600, split_traffic_blocks
from ipc.message_schema import FRAME_FLAG_DUAL, FRAME_FLAG_INVERTED

FRAME_SYMBOLS = 192
# Which candidate each channel kept: {(channel_id, candidate index): count}.
chosen = Counter()
_ralcwi_checks = None           # (matrix, parity) of the bundled RALCWI model; False if unavailable


def ralcwi_check_errors(fields):
    """How many RALCWI packet checks the frame's voice payload fails (0 = passes; 0 without the codec)."""
    global _ralcwi_checks
    if _ralcwi_checks is None:
        try:
            from core.audio.ralcwi_synth import model
            m = model()
            _ralcwi_checks = (np.asarray(m.matrix, np.int64) % 2, np.asarray(m.parity, np.int64))
        except Exception:
            _ralcwi_checks = False
    if not _ralcwi_checks:
        return 0
    payload = b"".join(block_strings_to_payloads_3600(split_traffic_blocks(fields)))
    bits = np.unpackbits(np.frombuffer(payload, np.uint8)).astype(np.int64)
    matrix, parity = _ralcwi_checks
    return int(((matrix @ bits + parity) % 2).sum())


PERFECT = (0, 0, 0)             # control CRC passes with no corrected bit: no candidate beats it


def _score(symbols, inverted, known=None):
    """Lower is better. ``known``: the channel's KnownSacch (a frame near one of the call's SACCH words counts as CRC-good)."""
    soft = decode_soft_symbols(symbols) * (-1 if inverted else 1)
    fields = parse_frame_symbols(dewhiten(quantize_float_symbols(soft)))
    try:
        rich = decode_rich(fields["RICH"])
    except Exception:
        return (1, 1, 0)
    if not rich.get("Parity_OK"):
        return (1, 1, 0)
    soft_fields = split_soft_bits(soft_bit_values(dewhiten_soft(soft)))
    if rich.get("F") == 0:
        pich = decode_sync_pich(fields, soft_fields)
        return (0, 0 if pich.get("CRC_OK") else 1, 0)
    sacch = decode_sacch_known(fields["SACCH"], soft_fields.get("SACCH"), known)
    errors = int(sacch.get("BitErrors") or 0)
    if rich.get("F") == 1 and inverted:          # RALCWI: the payload checks come before the SACCH CRC
        failed = ralcwi_check_errors(fields)
        return (0, (2 if failed else 0) + (0 if sacch.get("CRC_OK") else 1), failed + errors)
    if rich.get("F") == 1 and not inverted:      # AMBE; RALCWI has no Golay words here
        try:
            errors += sum(fec_demod_with_errors(p).c0_errors
                          for p in block_strings_to_payloads_3600(split_traffic_blocks(fields)))
        except Exception:
            pass
    return (0, 0 if sacch.get("CRC_OK") else 1, errors)


def resolve(packet, known=None):
    """The packet itself, or for a dual packet a plain one with the best candidate.

    A dual packet holds two or more 192-symbol candidates: the standard chain's
    frame, its re-extraction (core/rf/frame_refine.py), the weak chain's frame and
    its re-extraction, in that order, whichever exist. Ties keep the earlier one,
    so the loop's own standard frame wins unless another decodes better.
    """
    if not packet.flags & FRAME_FLAG_DUAL:
        return packet
    symbols = np.asarray(packet.symbols)
    candidates = [symbols[start:start + FRAME_SYMBOLS]
                  for start in range(0, len(symbols) - FRAME_SYMBOLS + 1, FRAME_SYMBOLS)]
    inverted = bool(packet.flags & FRAME_FLAG_INVERTED)
    best = 0
    if len(candidates) > 1:
        best_score = _score(candidates[0], inverted, known)
        for index in range(1, len(candidates)):
            if best_score == PERFECT:
                break           # nothing decodes better; skip the others' decoding
            score = _score(candidates[index], inverted, known)
            if score < best_score:
                best, best_score = index, score
    chosen[(packet.channel_id, best)] += 1
    return replace(packet, flags=packet.flags & ~FRAME_FLAG_DUAL, symbols=candidates[best])
