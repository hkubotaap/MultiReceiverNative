/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* key_store.c: secret key parse / format / pack / split (core.crypto.secret_key semantics). */
#include "key_store.h"
#include <stdio.h>
#include <string.h>

static int failures;
#define CHECK(ok, what) do { if (!(ok)) { fprintf(stderr, "FAIL: %s\n", what); ++failures; } } while (0)

static int parse(const char* text, int packed, int32_t* key) { return t98_key_parse(text, strlen(text), packed, key); }

int main(void) {
    int32_t key = -1;
    int series, code;
    char out[16];
    CHECK(parse("12345", 0, &key) == 0 && key == 12345, "plain code");
    CHECK(parse("10-12345", 0, &key) == 0 && key == ((10 << 15) | 12345), "series-code");
    CHECK(parse("\xe3\x80\x80 10-00001\t\n", 0, &key) == 0 && key == ((10 << 15) | 1), "unicode whitespace stripped");
    CHECK(parse("0", 0, &key) == 0 && key == 0 && parse("5-0", 0, &key) == 0 && key == 0, "code 0 is no key");
    CHECK(parse("", 0, &key) == T98_KEY_SYNTAX && parse("-", 0, &key) == T98_KEY_SYNTAX, "empty");
    CHECK(parse("1-2-3", 0, &key) == T98_KEY_SYNTAX && parse("１２", 0, &key) == T98_KEY_SYNTAX, "syntax");
    CHECK(parse("10 - 1", 0, &key) == T98_KEY_SYNTAX && parse("+1", 0, &key) == T98_KEY_SYNTAX, "inner spaces/sign");
    CHECK(parse("32768", 0, &key) == T98_KEY_RANGE && parse("16-1", 0, &key) == T98_KEY_RANGE, "range");
    CHECK(parse("99999999999999999999999", 0, &key) == T98_KEY_RANGE, "huge code");
    CHECK(parse("328045", 1, &key) == 0 && key == 328045, "packed");
    CHECK(parse("327680", 1, &key) == T98_KEY_INVALID && parse("999999999999999999", 1, &key) == T98_KEY_INVALID, "bad packed");
    CHECK(t98_key_split(328045, &series, &code) == 0 && series == 10 && code == 365, "split");
    CHECK(t98_key_split(10 << 15, &series, &code) == T98_KEY_INVALID && t98_key_split(-1, &series, &code), "split invalid");
    CHECK(t98_key_format(328045, out) == 8 && strcmp(out, "10-00365") == 0, "format series");
    CHECK(t98_key_format(42, out) == 2 && strcmp(out, "42") == 0 && t98_key_format(0, out) == 1, "format plain");
    CHECK(t98_key_format(T98_KEY_MAX + 1, out) == 0, "format invalid");
    if (failures) return 1;
    puts("key store ok");
    return 0;
}
