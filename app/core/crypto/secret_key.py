# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Series + radio display code, carried as one integer inside the application.

Standard keys retain their old values. Enhanced keys use series in bits 15..18
and code in bits 0..14. Files and user interfaces use ``series-code`` instead.

The functions run in C (native_ui/src/key_store.c via core.native_settings) when the library is
installed; the ``_reference_*`` Python below is what they match, used without it.
"""
from core import native_settings

MAX_CODE = 32767
MAX_SECRET_KEY = (15 << 15) | MAX_CODE


def _reference_pack(series, code):
    if (isinstance(series, bool) or isinstance(code, bool)
            or not isinstance(series, int) or not isinstance(code, int)
            or not 0 <= series <= 15 or not 0 <= code <= MAX_CODE):
        raise ValueError("Series must be 0..15 and code 0..32767")
    return (series << 15) | code if code else 0


def _reference_split(key):
    if (isinstance(key, bool) or not isinstance(key, int)
            or not 0 <= key <= MAX_SECRET_KEY or (key and not key & MAX_CODE)):
        raise ValueError("Invalid secret key")
    return key >> 15, key & MAX_CODE


def _reference_parse(value, *, allow_packed=False):
    if isinstance(value, int):
        _reference_split(value)
        return value
    if not isinstance(value, str):
        raise ValueError("Invalid secret key")
    text = value.strip()
    parts = text.split("-")
    if len(parts) not in (1, 2) or not all(p and p.isascii() and p.isdecimal() for p in parts):
        raise ValueError("Use 0..32767 or series-code, e.g. 10-12345")
    if len(parts) == 1:
        if allow_packed:
            key = int(parts[0])
            _reference_split(key)
            return key
        return _reference_pack(0, int(parts[0]))
    return _reference_pack(int(parts[0]), int(parts[1]))


def _reference_format(key):
    series, code = _reference_split(key)
    return f"{series}-{code:05d}" if series else str(code)


def _reference_valid(key):
    try:
        _reference_split(key)
        return True
    except ValueError:
        return False


REFERENCE = dict(pack_secret_key=_reference_pack, split_secret_key=_reference_split,
                 parse_secret_key=_reference_parse, format_secret_key=_reference_format,
                 valid_secret_key=_reference_valid)
_native = native_settings.library()
_chosen = REFERENCE if _native is None else {name: getattr(_native, name) for name in REFERENCE}
pack_secret_key = _chosen["pack_secret_key"]
split_secret_key = _chosen["split_secret_key"]
parse_secret_key = _chosen["parse_secret_key"]
format_secret_key = _chosen["format_secret_key"]
valid_secret_key = _chosen["valid_secret_key"]
