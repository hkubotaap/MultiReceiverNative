# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from core.crypto.native_secret import xor_burst


THUMBDV_MAP = [
    0, 18, 36, 1, 19, 37, 2, 20, 38,
    3, 21, 39, 4, 22, 40, 5, 23, 41,
    6, 24, 42, 7, 25, 43, 8, 26, 44,
    9, 27, 45, 10, 28, 46, 11, 29, 47,
    12, 30, 48, 13, 31, 14, 32, 15, 33,
    16, 34, 17, 35,
]


def descramble_burst(payloads, key_196):
    if len(payloads) != 4 or any(len(frame) != 7 for frame in payloads):
        raise ValueError("Expected four seven-byte voice frames")
    output = xor_burst(b"".join(payloads), key_196)
    return [output[i:i+7] for i in range(0, 28, 7)]
