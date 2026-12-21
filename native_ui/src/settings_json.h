/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_SETTINGS_JSON_H
#define T98_SETTINGS_JSON_H
/* JSON for the settings and key files (config/settings.json, audio_settings.json, recording_keys.json):
 * a value tree, a strict reader and a writer whose bytes equal Python's json.dumps(ensure_ascii=False)
 * with the default or indent/sort_keys styles. Plain C, no Python.
 *
 * The reader accepts a subset of what json.loads accepts and never more: anything it is not sure about
 * (a syntax error, invalid UTF-8, a repeated key, very deep nesting, integers longer than Python converts)
 * returns SJ_REFERENCE, and a Python caller then uses json.loads for the exact reference result.
 *
 * Values are 24 bytes: integers within int64 are held directly (longer ones as their digits), and keys up to
 * 15 bytes live inside the member, so a key cache of thousands of records stays close to Python's size. */
#include <stddef.h>
#include <stdint.h>

enum { SJ_NULL, SJ_FALSE, SJ_TRUE, SJ_INT, SJ_FLOAT, SJ_STRING, SJ_ARRAY, SJ_OBJECT };
enum { SJ_OK = 0, SJ_REFERENCE = 1, SJ_NOMEM = 2 };

typedef struct SjMember SjMember;
typedef struct SjValue {
    unsigned char kind;
    unsigned char big;       /* SJ_INT beyond int64: the decimal digits are in text */
    uint32_t count, capacity;   /* SJ_ARRAY / SJ_OBJECT */
    uint32_t length;         /* SJ_STRING (and a big SJ_INT): bytes in text */
    union {
        char* text;          /* SJ_STRING: UTF-8 (WTF-8 for lone surrogates), NUL-terminated */
        double number;       /* SJ_FLOAT */
        long long integer;   /* SJ_INT within int64 */
        struct SjValue* items;
        SjMember* members;   /* in insertion order */
    };
} SjValue;
struct SjMember {
    union {
        char* heap;
        char local[16];      /* keys up to 15 bytes, NUL-terminated */
    } key;
    uint32_t key_length;
    SjValue value;
};

typedef struct {
    char* data;
    size_t length, capacity;
} SjBuffer;

static inline const char* sj_key(const SjMember* m) { return m->key_length < 16 ? m->key.local : m->key.heap; }

int sj_parse(const char* data, size_t length, SjValue* out);   /* out is SJ_NULL on failure */
void sj_free(SjValue* value);
void sj_buffer_free(SjBuffer* buffer);

/* indent SJ_COMPACT: separators ", " / ": " on one line (json.dumps default); SJ_TIGHT: "," / ":"
 * (separators=(",", ":")); indent >= 0: "," and ": " with newlines and indent spaces per level.
 * sort_keys: members by key (code point order). crlf: "\r\n" line ends (Python text mode).
 * SJ_REFERENCE when a string holds a lone surrogate (Python cannot encode it to UTF-8 either). */
#define SJ_COMPACT (-1)
#define SJ_TIGHT (-2)
int sj_write(const SjValue* value, int indent, int sort_keys, int crlf, SjBuffer* out);
/* Appending to a buffer (for documents written piece by piece): raw text, a quoted JSON string, a value. */
int sj_append_raw(SjBuffer* out, const char* text, size_t length);
int sj_append_string(SjBuffer* out, const char* text, size_t length);
int sj_append_value(SjBuffer* out, const SjValue* value, int indent, int sort_keys, int crlf);
/* Python repr() of a float as json.dumps writes it (NaN, Infinity, -Infinity for the non-finite). */
size_t sj_float_text(double value, char out[32]);
/* The decimal text of an SJ_INT into out[24] (big integers: their stored digits, not copied). */
const char* sj_int_digits(const SjValue* value, char out[24], size_t* length);

/* Building and editing. Strings are copied. */
SjValue sj_null(void);
int sj_string(SjValue* out, const char* text, size_t length);
int sj_int_text(SjValue* out, const char* digits, size_t length);   /* decimal, optional '-' */
SjValue sj_int(long long value);
SjValue sj_float(double value);
SjValue sj_bool(int value);
SjValue sj_array(void);
SjValue sj_object(void);
int sj_append(SjValue* array, SjValue item);                                   /* takes item */
int sj_set(SjValue* object, const char* key, size_t key_length, SjValue value);  /* takes value; replaces in place */
int sj_push(SjValue* object, const char* key, size_t key_length, SjValue value); /* takes value; key known to be new */
SjValue* sj_get(const SjValue* object, const char* key, size_t key_length);
int sj_remove(SjValue* object, const char* key, size_t key_length);            /* 1 when removed */
int sj_copy(const SjValue* value, SjValue* out);
int sj_equal(const SjValue* a, const SjValue* b);                              /* as Python == after loading */
#endif
