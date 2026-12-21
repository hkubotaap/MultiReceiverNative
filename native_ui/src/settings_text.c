/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Python str whitespace and line boundaries over UTF-8 (see settings_text.h). */
#include "settings_text.h"

size_t t98_space_at(const char* text, size_t length, size_t at) {
    const unsigned char* s = (const unsigned char*)text;
    const unsigned c = s[at];
    if ((c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x20)) return 1;
    if (c == 0xc2 && at + 1 < length) return s[at + 1] == 0x85 || s[at + 1] == 0xa0 ? 2 : 0;   /* U+0085, U+00A0 */
    if (c == 0xe1 && at + 2 < length) return s[at + 1] == 0x9a && s[at + 2] == 0x80 ? 3 : 0;   /* U+1680 */
    if (c == 0xe2 && at + 2 < length) {   /* U+2000..200A, 2028, 2029, 202F, 205F */
        const unsigned b = s[at + 1], d = s[at + 2];
        return (b == 0x80 && ((d >= 0x80 && d <= 0x8a) || d == 0xa8 || d == 0xa9 || d == 0xaf)) || (b == 0x81 && d == 0x9f)
                   ? 3 : 0;
    }
    if (c == 0xe3 && at + 2 < length) return s[at + 1] == 0x80 && s[at + 2] == 0x80 ? 3 : 0;   /* U+3000 */
    return 0;
}

void t98_strip(const char* text, size_t length, size_t* first, size_t* last) {
    const unsigned char* s = (const unsigned char*)text;
    size_t a = 0, b = length, size;
    while (a < b && (size = t98_space_at(text, length, a))) a += size;
    while (b > a) {
        size_t start = b - 1;
        while (start > a && (s[start] & 0xc0) == 0x80 && b - start < 4) --start;
        if ((size = t98_space_at(text, length, start)) == 0 || start + size != b) break;
        b = start;
    }
    *first = a;
    *last = b;
}

size_t t98_line_break_at(const char* text, size_t length, size_t at) {
    const unsigned char* s = (const unsigned char*)text;
    const unsigned c = s[at];
    if (c == '\r') return at + 1 < length && s[at + 1] == '\n' ? 2 : 1;
    if (c == '\n' || c == 0x0b || c == 0x0c || c == 0x1c || c == 0x1d || c == 0x1e) return 1;
    if (c == 0xc2 && at + 1 < length && s[at + 1] == 0x85) return 2;                                 /* U+0085 */
    if (c == 0xe2 && at + 2 < length && s[at + 1] == 0x80 && (s[at + 2] == 0xa8 || s[at + 2] == 0xa9)) return 3;   /* U+2028/9 */
    return 0;
}
