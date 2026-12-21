# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np


FRAME_STRUCTURE = (
    ("SW", 20),
    ("RICH", 16),
    ("SACCH", 60),
    ("TCH1", 144),
    ("TCH2", 144),
)


def quantize_float_symbols(raw_symbols):
    """+3 above 2, +1 in (0, 2], -1 in (-2, 0], -3 at or below -2, 0 for NaN (int8)."""
    raw_array = np.asarray(raw_symbols, dtype=np.float32)
    symbols = np.where(raw_array > 0.0, np.where(raw_array > 2.0, 3, 1),
                       np.where(raw_array <= -2.0, -3, -1)).astype(np.int8)
    nan = np.isnan(raw_array)
    if nan.any():
        symbols[nan] = 0
    return symbols


# Soft symbols travel as int8 in units of 1/16 symbol level (+-3 -> +-48).
SOFT_SYMBOL_SCALE = 16


def encode_soft_symbols(raw_symbols):
    """int8 soft symbols that quantize exactly like ``raw_symbols``.

    Rounding to 1/16 could move a value across a decision threshold (0, +-2),
    so those few values are nudged back to the side the float was on.
    """
    raw = np.asarray(raw_symbols, dtype=np.float32)
    scale = SOFT_SYMBOL_SCALE
    soft = np.clip(np.round(raw * scale), -127, 127).astype(np.int16)
    edge = 2 * scale
    soft[(raw > 2.0) & (soft <= edge)] = edge + 1
    soft[(raw > 0.0) & (raw <= 2.0) & (soft < 1)] = 1
    soft[(raw > -2.0) & (raw <= 0.0) & (soft <= -edge)] = -edge + 1
    soft[(raw <= 0.0) & (soft > 0)] = 0
    return soft.astype(np.int8)


def decode_soft_symbols(soft_symbols):
    return np.asarray(soft_symbols, dtype=np.int8).astype(np.float32) / SOFT_SYMBOL_SCALE


def soft_bit_values(symbols):
    """Two soft values per (dewhitened) symbol, MSB then LSB; positive = bit 0.

    Matches symbols_to_bit_values: the MSB is the sign (1 for -1/-3) and the
    LSB marks the outer levels (+-3), decided at +-2.
    """
    values = np.asarray(symbols, dtype=np.float64)
    return np.stack((values, 2.0 - np.abs(values)), axis=1).reshape(-1)


SOFT_BITS_SCALE = SOFT_SYMBOL_SCALE    # int8 steps per symbol level unit when packing soft bits


def pack_soft_bits(values):
    """Soft bit values (positive = bit 0, larger = surer) -> hex of int8 (scaled, clipped to +-127)."""
    scaled = np.clip(np.rint(np.asarray(values, dtype=np.float64) * SOFT_BITS_SCALE), -127, 127)
    return scaled.astype(np.int8).tobytes().hex()


def unpack_soft_bits(text, count):
    """pack_soft_bits output -> float32 values, or None when it is not ``count`` int8 values."""
    try:
        data = bytes.fromhex(text) if isinstance(text, str) else b""
    except ValueError:
        return None
    if len(data) != count:
        return None
    return np.frombuffer(data, dtype=np.int8).astype(np.float32) / SOFT_BITS_SCALE


def split_soft_bits(soft_bits):
    """Per-field slices of soft_bit_values output, keyed like split_frame_binary_string."""
    fields = {}
    current_bit_index = 0
    for name, bit_length in FRAME_STRUCTURE:
        fields[name] = soft_bits[current_bit_index : current_bit_index + bit_length]
        current_bit_index += bit_length
    return fields


def symbols_to_bit_values(symbols):
    symbol_array = np.asarray(symbols, dtype=np.int8)
    mapped = np.zeros(symbol_array.shape, dtype=np.uint8)
    mapped[symbol_array == -3] = 3
    mapped[symbol_array == -1] = 2
    mapped[symbol_array == 1] = 0
    mapped[symbol_array == 3] = 1
    return mapped


# "00", "01", "10", "11" as ASCII codes, indexed by a symbol's two-bit value
_BIT_PAIRS = np.array([[48, 48], [48, 49], [49, 48], [49, 49]], dtype=np.uint8)


def symbols_to_binary_string(symbols):
    mapped = symbols_to_bit_values(symbols)
    if mapped.ndim != 1:
        return "".join(f"{value:02b}" for value in mapped)
    return _BIT_PAIRS[mapped].tobytes().decode("ascii")


def split_frame_binary_string(frame_bits):
    fields = {}
    current_bit_index = 0
    for name, bit_length in FRAME_STRUCTURE:
        fields[name] = frame_bits[current_bit_index : current_bit_index + bit_length]
        current_bit_index += bit_length
    return fields


def parse_frame_symbols(symbols):
    return split_frame_binary_string(symbols_to_binary_string(symbols))


def format_binary_string(bin_str, chunk_size=8):
    return " ".join(
        bin_str[index : index + chunk_size]
        for index in range(0, len(bin_str), chunk_size)
    )