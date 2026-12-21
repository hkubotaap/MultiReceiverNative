/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_SETTINGS_TEXT_H
#define T98_SETTINGS_TEXT_H
/* Python str semantics over UTF-8 text that the settings code relies on. Plain C. */
#include <stddef.h>

/* Byte length of the whitespace code point (str.isspace()) at text[at], or 0 when it is not one. */
size_t t98_space_at(const char* text, size_t length, size_t at);
/* str.strip(): the stripped range [*first, *last) of text[0..length). */
void t98_strip(const char* text, size_t length, size_t* first, size_t* last);
/* str.splitlines() boundary at text[at]: its byte length (2 for "\r\n"), or 0. */
size_t t98_line_break_at(const char* text, size_t length, size_t at);
#endif
