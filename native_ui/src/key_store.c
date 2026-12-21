/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Secret key parsing and formatting (see key_store.h). */
#include "key_store.h"
#include "settings_text.h"
#include <stdio.h>

int t98_key_pack(int64_t series, int64_t code, int32_t* key) {
    if (series < 0 || series > 15 || code < 0 || code > T98_KEY_MAX_CODE) return T98_KEY_RANGE;
    *key = code ? (int32_t)((series << 15) | code) : 0;
    return T98_KEY_OK;
}

int t98_key_split(int64_t key, int* series, int* code) {
    if (key < 0 || key > T98_KEY_MAX || (key && !(key & T98_KEY_MAX_CODE))) return T98_KEY_INVALID;
    *series = (int)(key >> 15);
    *code = (int)(key & T98_KEY_MAX_CODE);
    return T98_KEY_OK;
}

/* ASCII digits [first, last) as a value, saturating above 10^12 (larger values are out of every range). */
static int digits(const char* text, size_t first, size_t last, int64_t* value) {
    int64_t v = 0;
    if (first == last) return 0;
    for (size_t i = first; i < last; ++i) {
        if (text[i] < '0' || text[i] > '9') return 0;
        if (v < 1000000000000LL) v = v * 10 + (text[i] - '0');
    }
    *value = v;
    return 1;
}

int t98_key_parse(const char* text, size_t length, int allow_packed, int32_t* key) {
    size_t first, last;
    t98_strip(text, length, &first, &last);
    size_t dash = last, dashes = 0;
    for (size_t i = first; i < last; ++i)
        if (text[i] == '-') {
            if (!dashes) dash = i;
            ++dashes;
        }
    int64_t a = 0, b = 0;
    if (dashes > 1 || !digits(text, first, dash, &a) || (dashes && !digits(text, dash + 1, last, &b)))
        return T98_KEY_SYNTAX;
    if (dashes) return t98_key_pack(a, b, key);
    if (!allow_packed) return t98_key_pack(0, a, key);
    int series, code;
    if (t98_key_split(a, &series, &code)) return T98_KEY_INVALID;
    *key = (int32_t)a;
    return T98_KEY_OK;
}

size_t t98_key_format(int64_t key, char out[16]) {
    int series, code;
    if (t98_key_split(key, &series, &code)) {
        out[0] = 0;
        return 0;
    }
    const int n = series ? snprintf(out, 16, "%d-%05d", series, code) : snprintf(out, 16, "%d", code);
    return n > 0 ? (size_t)n : 0;
}
