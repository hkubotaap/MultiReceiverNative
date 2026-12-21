# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from core.protocol.sacch import TRELLIS


def _tch_coded_order():
    """Received bit index for each depunctured code bit (None = punctured)."""
    deinterleaved = [0] * 144
    for col in range(16):
        for row in range(9):
            deinterleaved[row * 16 + col] = col * 9 + row

    order = []
    index = 0
    for _ in range(48):
        order.append(deinterleaved[index])
        index += 1
        order.append(None)
        order.append(deinterleaved[index])
        index += 1
        order.append(deinterleaved[index])
        index += 1
    return order


TCH_CODED_ORDER = _tch_coded_order()


def encode_coded_tch(message_bits) -> str:
    """The 144 coded bits of an 80-bit message (inverse of decode_coded_tch):
    CRC12, K=5 code with a 4-bit zero tail, 3/4 puncture, 9x16 interleave."""
    msg = [int(bit) for bit in message_bits]
    if len(msg) != 80:
        raise ValueError(f"TCH message must be exactly 80 bits, got {len(msg)}")
    _ok, crc = crc12_check(msg, [0] * 12)
    state, coded = 0, []
    for bit in msg + crc + [0, 0, 0, 0]:
        state, g1, g2 = TRELLIS[(state, bit)]
        coded.append((g1, g2))
    punctured = []
    for first, second in zip(coded[0::2], coded[1::2]):          # keep g1 | g1 g2 per two steps
        punctured += [first[0], second[0], second[1]]
    out = [0] * 144
    for col in range(16):
        for row in range(9):
            out[col * 9 + row] = punctured[row * 16 + col]
    return "".join(map(str, out))


def decode_coded_tch(bits_str: str, soft=None, zero_bits=()):
    """Channel-decode one 144-bit TCH half coded like PICH.

    9x16 de-interleave, 3/4 de-puncture, K=5 rate-1/2 Viterbi (same code as
    SACCH). Returns (92 decoded bits = 80 message + 12 CRC, corrected bit errors).
    With ``soft`` (144 per-bit soft values) the Viterbi decodes those instead;
    ``zero_bits`` (soft only) are message bit positions known to be 0.
    """
    if len(bits_str) != 144:
        raise ValueError(f"TCH block must be exactly 144 bits, got {len(bits_str)}")

    if soft is not None:
        from core.protocol.viterbi import decode

        values = [0.0 if index is None else float(soft[index]) for index in TCH_CODED_ORDER]
        return decode(values, 96, 92, zero_steps=zero_bits)

    bits = [int(bit) for bit in bits_str]
    depunctured = [None if index is None else bits[index] for index in TCH_CODED_ORDER]

    metrics = {state: (float("inf"), []) for state in range(16)}
    metrics[0] = (0, [])

    for step in range(96):
        r1 = depunctured[step * 2]
        r2 = depunctured[step * 2 + 1]
        new_metrics = {state: (float("inf"), []) for state in range(16)}
        valid_bits = (0, 1) if step < 92 else (0,)
        for state, (cost, history) in metrics.items():
            if cost == float("inf"):
                continue
            for bit in valid_bits:
                next_state, g1_out, g2_out = TRELLIS[(state, bit)]
                dist = 0
                if r1 is not None and r1 != g1_out:
                    dist += 1
                if r2 is not None and r2 != g2_out:
                    dist += 1
                new_cost = cost + dist
                if new_cost < new_metrics[next_state][0]:
                    new_metrics[next_state] = (new_cost, history + [bit])
        metrics = new_metrics

    return metrics[0][1], metrics[0][0]


def crc12_check(msg_bits, crc_bits_received):
    """CRC12 over the 80 message bits. Returns (ok, calculated CRC bits)."""
    register = [1] * 12
    for bit in msg_bits:
        feedback = bit ^ register[11]
        next_register = [0] * 12
        next_register[0] = feedback
        next_register[1] = register[0] ^ feedback
        next_register[2] = register[1] ^ feedback
        next_register[3] = register[2] ^ feedback
        next_register[4] = register[3]
        next_register[5] = register[4]
        next_register[6] = register[5]
        next_register[7] = register[6]
        next_register[8] = register[7]
        next_register[9] = register[8]
        next_register[10] = register[9]
        next_register[11] = register[10] ^ feedback
        register = next_register

    crc_calculated = register[::-1]
    # Reversed bit order is not accepted: of 284,000 TCH blocks (2026-11-14) the
    # reversed order alone passed only at 11-12 corrected bits, i.e. by chance.
    crc_ok = crc_calculated == crc_bits_received
    return crc_ok, crc_calculated


# Sync bursts seen so far (3 radios, 2026-10-20..23) carry a PICH whose 44
# reserve bits are 0 and a TCH2 holding an all-zero message.
PICH_RESERVE_BITS = range(36, 80)
# Share of TCH2 hard bits that must match the all-zero message's code before
# the reserve bits are assumed 0: a sync burst too weak for the plain PICH
# decode still matches ~0.75 (noise ~0.5, 99.99th percentile 0.66).
SYNC_TCH2_MATCH = 0.70
# ... or reserve bits of the plain decode that must already be 0 (of 44). Not
# every radio sends the all-zero TCH2 (3R ch27, 2026-10-23: match 0.50), but a
# weak burst's plain decode keeps its reserve bits 0 where noise gives ~22
# (P(>= 38 by chance) ~ 4e-7).
SYNC_RESERVE_ZEROS = 38


def decode_pich(pich_bits_str: str, soft=None, reserve_zero=False) -> dict:
    """``reserve_zero`` (soft only): decode with the reserve bits known to be 0,
    which reads PICHs ~1.5-2 dB weaker (decode_sync_pich decides when)."""
    if len(pich_bits_str) != 144:
        raise ValueError(f"PICH must be exactly 144 bits, got {len(pich_bits_str)}")

    zero_bits = PICH_RESERVE_BITS if reserve_zero and soft is not None else ()
    decoded_bits, corrected_errors = decode_coded_tch(pich_bits_str, soft, zero_bits)

    msg_bits = decoded_bits[:80]
    crc_bits_received = decoded_bits[80:92]
    crc_ok, crc_calculated = crc12_check(msg_bits, crc_bits_received)

    csm_bits = msg_bits[:36]
    csm_str = ""
    for index in range(9):
        digit_bits = csm_bits[index * 4 : index * 4 + 4]
        digit_val = int("".join(map(str, digit_bits)), 2)
        csm_str += f"{digit_val:X}"

    reserve_bits = msg_bits[36:80]

    return {
        "CSM": csm_str,
        "Reserve": "".join(map(str, reserve_bits)),
        "CRC_OK": crc_ok,
        "CRC_Recv": "".join(map(str, crc_bits_received)),
        "CRC_Calc": "".join(map(str, crc_calculated)),
        "BitErrors": corrected_errors,
    }


def decode_nonvoice_tch(bits_str: str, soft=None) -> dict:
    """Non-voice (data) TCH half: same channel coding as PICH, 80-bit payload.

    Verified on received 非音声2 (RICH M=4) bursts, which pass CRC12 with few
    corrected bits. 非音声1 (M=0) frames seen so far do not use this coding.
    """
    decoded_bits, corrected_errors = decode_coded_tch(bits_str, soft)
    msg_bits = decoded_bits[:80]
    crc_ok, _ = crc12_check(msg_bits, decoded_bits[80:92])
    data = bytes(int("".join(map(str, msg_bits[i:i + 8])), 2) for i in range(0, 80, 8))
    return {"data": data, "CRC_OK": crc_ok, "BitErrors": corrected_errors}


SYNC_TCH2_CODED = encode_coded_tch([0] * 80)


def sync_tch2_match(tch2_bits_str: str) -> float:
    """Share of a sync burst's TCH2 bits equal to the all-zero message's code."""
    if len(tch2_bits_str) != 144:
        return 0.0
    return sum(a == b for a, b in zip(tch2_bits_str, SYNC_TCH2_CODED)) / 144.0


def decode_sync_pich(fields, soft_fields=None) -> dict:
    """The PICH of a sync burst (F=0): a plain decode, and when its CRC fails a
    second one with the reserve bits assumed 0 -- only if the burst's TCH2 looks
    like the known all-zero block or the plain decode already has (nearly) all
    reserve bits 0, and kept only with a CRC pass and an all-decimal CSM (then
    "ReserveAssumed": True)."""
    soft_fields = soft_fields or {}
    pich = decode_pich(fields["TCH1"], soft_fields.get("TCH1"))
    if pich.get("CRC_OK") or soft_fields.get("TCH1") is None:
        return pich
    if (sync_tch2_match(fields.get("TCH2", "")) < SYNC_TCH2_MATCH
            and str(pich.get("Reserve", "")).count("0") < SYNC_RESERVE_ZEROS):
        return pich
    assumed = decode_pich(fields["TCH1"], soft_fields.get("TCH1"), reserve_zero=True)
    if assumed.get("CRC_OK") and str(assumed.get("CSM", "")).isdigit():
        assumed["ReserveAssumed"] = True
        return assumed
    listed = _list_decode_pich(soft_fields["TCH1"])
    if listed is not None:
        listed["ReserveAssumed"] = True
        return listed
    return pich


# Paths of the CRC-aided list decode (~4 ms). 3R ch27 2026-10-23: the right CSM
# was path 13 while the best path had one CSM bit and the CRC wrong.
SYNC_LIST_PATHS = 32


def _list_decode_pich(soft):
    """The best of SYNC_LIST_PATHS reserve-zero paths that passes CRC12 with an
    all-decimal CSM, as a decode_pich result ("ListRank": its path), or None."""
    from core.protocol.viterbi import list_decode

    values = [0.0 if index is None else float(soft[index]) for index in TCH_CODED_ORDER]
    for rank, (_cost, bits) in enumerate(list_decode(values, 96, 92, PICH_RESERVE_BITS, SYNC_LIST_PATHS)):
        msg_bits, crc_bits = bits[:80], bits[80:92]
        crc_ok, crc_calculated = crc12_check(msg_bits, crc_bits)
        csm = "".join(f"{int(''.join(map(str, msg_bits[i * 4:i * 4 + 4])), 2):X}" for i in range(9))
        if crc_ok and csm.isdigit():
            return {"CSM": csm, "Reserve": "".join(map(str, msg_bits[36:80])), "CRC_OK": True,
                    "CRC_Recv": "".join(map(str, crc_bits)), "CRC_Calc": "".join(map(str, crc_calculated)),
                    "BitErrors": None, "ListRank": rank}
    return None
