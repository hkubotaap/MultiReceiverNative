# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from core.crypto.secret_key import pack_secret_key, split_secret_key
from core.crypto.native_secret import parameters, pn_bits

# Compatibility exports; the C engine owns the protocol parameter tables.
MASKS, OFFSETS = parameters()


def generate_pn_sequence_196(initial_state, series=None):
    """Natural-order PN, reset per burst; key=0 always means no privacy.

    Accept an internal packed key, or an explicit radio code and series.
    """
    key = initial_state if series is None else pack_secret_key(series, initial_state)
    series, code = split_secret_key(key)
    return pn_bits(series, code)
