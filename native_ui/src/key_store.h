/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_KEY_STORE_H
#define T98_KEY_STORE_H
/* Secret keys (series + radio display code) as core.crypto.secret_key defines them: one integer with the
 * series in bits 15..18 and the code in bits 0..14; files and screens use "series-code" ("10-12345") or a
 * plain code for series 0. Plain C, no Python: the Python bridge is settings_store_py.c. */
#include <stddef.h>
#include <stdint.h>

#define T98_KEY_MAX_CODE 32767
#define T98_KEY_MAX ((15 << 15) | T98_KEY_MAX_CODE)

/* Results; the messages are the ValueError texts of the Python module. */
enum { T98_KEY_OK = 0, T98_KEY_INVALID = 1, T98_KEY_RANGE = 2, T98_KEY_SYNTAX = 3 };
#define T98_KEY_INVALID_TEXT "Invalid secret key"
#define T98_KEY_RANGE_TEXT "Series must be 0..15 and code 0..32767"
#define T98_KEY_SYNTAX_TEXT "Use 0..32767 or series-code, e.g. 10-12345"

/* pack_secret_key: (series << 15) | code, or 0 when the code is 0. */
int t98_key_pack(int64_t series, int64_t code, int32_t* key);
/* split_secret_key: a valid key (0, or a non-zero code in range) into series and code. */
int t98_key_split(int64_t key, int* series, int* code);
/* parse_secret_key for text (UTF-8, not NUL-terminated): surrounding whitespace as Python str.strip(),
 * then "code", "series-code" or, with allow_packed, a packed integer. ASCII digits only. */
int t98_key_parse(const char* text, size_t length, int allow_packed, int32_t* key);
/* format_secret_key: "series-ccccc" (code zero-padded to 5) or just the code for series 0. Writes a NUL-
 * terminated text of at most 15 bytes into out[16] and returns its length, or 0 for an invalid key. */
size_t t98_key_format(int64_t key, char out[16]);
#endif
