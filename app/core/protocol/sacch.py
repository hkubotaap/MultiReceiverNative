# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
def _build_trellis():
    trellis = {}
    for state in range(16):
        for bit in (0, 1):
            x_t = bit
            x_t1 = (state >> 3) & 1
            x_t2 = (state >> 2) & 1
            x_t3 = (state >> 1) & 1
            x_t4 = state & 1
            next_state = (bit << 3) | (state >> 1)
            g1_out = x_t ^ x_t3 ^ x_t4
            g2_out = x_t ^ x_t1 ^ x_t2 ^ x_t4
            trellis[(state, bit)] = (next_state, g1_out, g2_out)
    return trellis


TRELLIS = _build_trellis()


def _bits_to_int(bit_list):
    return int("".join(map(str, bit_list)), 2)


def _sacch_coded_order():
    """Received bit index for each depunctured code bit (None = punctured)."""
    deinterleaved = [0] * 60
    for col in range(12):
        for row in range(5):
            deinterleaved[row * 12 + col] = col * 5 + row

    order = []
    index = 0
    for _ in range(6):
        for puncture_index in range(6):
            order.append(deinterleaved[index])
            index += 1
            if puncture_index in (2, 5):
                order.append(None)
            else:
                order.append(deinterleaved[index])
                index += 1
    return order


SACCH_CODED_ORDER = _sacch_coded_order()


def decode_sacch(sacch_bits_str: str, soft=None) -> dict:
    """Decode SACCH from 60 hard bits, or from their soft values when given.

    ``soft`` holds 60 per-bit soft values (positive = 0, see
    core.protocol.viterbi); the hard bit string is then only length-checked.
    """
    if len(sacch_bits_str) != 60:
        raise ValueError(f"SACCH must be exactly 60 bits, got {len(sacch_bits_str)} bits.")

    if soft is not None:
        from core.protocol.viterbi import decode

        values = [0.0 if index is None else float(soft[index]) for index in SACCH_CODED_ORDER]
        decoded_bits, corrected_errors = decode(values, 36, 32)
        return _sacch_result(decoded_bits, corrected_errors)

    sacch_bits = [int(bit) for bit in sacch_bits_str]
    depunctured = [None if index is None else sacch_bits[index] for index in SACCH_CODED_ORDER]

    metrics = {state: (float("inf"), []) for state in range(16)}
    metrics[0] = (0, [])

    for step in range(36):
        r1 = depunctured[step * 2]
        r2 = depunctured[step * 2 + 1]
        new_metrics = {state: (float("inf"), []) for state in range(16)}
        valid_bits = (0, 1) if step < 32 else (0,)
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

    return _sacch_result(metrics[0][1], metrics[0][0])


def _sacch_result(decoded_bits, corrected_errors):
    msg_bits = decoded_bits[:26]
    crc_bits_received = decoded_bits[26:32]

    register = [1, 1, 1, 1, 1, 1]
    for bit in msg_bits:
        feedback = bit ^ register[5]
        register = [feedback, register[0] ^ feedback, register[1] ^ feedback, register[2], register[3], register[4] ^ feedback]

    crc_calculated = [register[5], register[4], register[3], register[2], register[1], register[0]]
    # Only this bit order is a real CRC: of 311,000 frames decoded with at most 2
    # corrected bits (2026-11-13/14) none passed in the reversed order alone, while
    # noisy ones did at chance level (~1/64). Accepting both doubled the false passes.
    crc_ok = crc_calculated == crc_bits_received

    return {
        "F": msg_bits[0],
        "Wr": _bits_to_int(msg_bits[1:3]),
        "MsgType": _bits_to_int(msg_bits[3:8]),
        "CallStat": _bits_to_int(msg_bits[8:10]),
        "UserCode": _bits_to_int(msg_bits[10:19]),
        "MakerCode": _bits_to_int(msg_bits[19:26]),
        "CRC_OK": crc_ok,
        "CRC_Recv": "".join(map(str, crc_bits_received)),
        "CRC_Calc": "".join(map(str, crc_calculated)),
        "BitErrors": corrected_errors,
    }