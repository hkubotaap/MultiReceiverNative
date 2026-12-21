/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Settings JSON (see settings_json.h). The grammar is json.loads' C scanner's: ASCII numbers, the
 * NaN / Infinity / -Infinity literals, strict strings (no raw control characters), \u escapes with
 * surrogate pairs joined and lone surrogates kept. */
#include "settings_json.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SJ_MAX_DEPTH 400
#define SJ_MAX_INT_DIGITS 4300   /* Python's int max_str_digits: longer integers make json.loads raise */

/* ---- values -------------------------------------------------------------------------------------- */
SjValue sj_null(void) { SjValue v; memset(&v, 0, sizeof v); v.kind = SJ_NULL; return v; }
SjValue sj_bool(int value) { SjValue v = sj_null(); v.kind = value ? SJ_TRUE : SJ_FALSE; return v; }
SjValue sj_float(double value) { SjValue v = sj_null(); v.kind = SJ_FLOAT; v.number = value; return v; }
SjValue sj_int(long long value) { SjValue v = sj_null(); v.kind = SJ_INT; v.integer = value; return v; }
SjValue sj_array(void) { SjValue v = sj_null(); v.kind = SJ_ARRAY; return v; }
SjValue sj_object(void) { SjValue v = sj_null(); v.kind = SJ_OBJECT; return v; }

static char* copy_text(const char* text, size_t length) {
    char* out = (char*)malloc(length + 1);
    if (!out) return NULL;
    if (length) memcpy(out, text, length);
    out[length] = 0;
    return out;
}

int sj_string(SjValue* out, const char* text, size_t length) {
    *out = sj_null();
    if (length > 0xffffffffu || !(out->text = copy_text(text, length))) return SJ_NOMEM;
    out->kind = SJ_STRING;
    out->length = (uint32_t)length;
    return SJ_OK;
}

int sj_int_text(SjValue* out, const char* digits, size_t length) {
    const int negative = length && digits[0] == '-';
    unsigned long long magnitude = 0;
    size_t i;
    int fits = length > (size_t)negative;
    for (i = (size_t)negative; i < length && fits; ++i) {
        const unsigned d = (unsigned)(digits[i] - '0');
        if (d > 9 || magnitude > (9223372036854775808ULL - d) / 10) fits = 0;
        else magnitude = magnitude * 10 + d;
    }
    if (fits && (negative || magnitude <= 9223372036854775807ULL)) {
        /* "-0" is the integer 0, as Python reads it */
        *out = sj_int(negative ? (magnitude ? -(long long)(magnitude - 1) - 1 : 0) : (long long)magnitude);
        return SJ_OK;
    }
    if (sj_string(out, digits, length)) return SJ_NOMEM;
    out->kind = SJ_INT;
    out->big = 1;
    return SJ_OK;
}

const char* sj_int_digits(const SjValue* v, char out[24], size_t* length) {
    if (v->big) {
        *length = v->length;
        return v->text;
    }
    *length = (size_t)snprintf(out, 24, "%lld", v->integer);
    return out;
}

static void free_key(SjMember* m) {
    if (m->key_length >= 16) free(m->key.heap);
}

void sj_free(SjValue* v) {
    uint32_t i;
    if (!v) return;
    switch (v->kind) {
    case SJ_STRING: free(v->text); break;
    case SJ_INT: if (v->big) free(v->text); break;
    case SJ_ARRAY:
        for (i = 0; i < v->count; ++i) sj_free(&v->items[i]);
        free(v->items);
        break;
    case SJ_OBJECT:
        for (i = 0; i < v->count; ++i) {
            free_key(&v->members[i]);
            sj_free(&v->members[i].value);
        }
        free(v->members);
        break;
    default: break;
    }
    *v = sj_null();
}

void sj_buffer_free(SjBuffer* b) {
    free(b->data);
    b->data = NULL;
    b->length = b->capacity = 0;
}

static int grow(void** data, uint32_t* capacity, uint32_t count, size_t size) {
    uint32_t wanted;
    void* bigger;
    if (count < *capacity) return SJ_OK;
    if (*capacity >= 0x40000000u) return SJ_NOMEM;
    wanted = *capacity ? *capacity * 2 : 4;
    bigger = realloc(*data, (size_t)wanted * size);
    if (!bigger) return SJ_NOMEM;
    *data = bigger;
    *capacity = wanted;
    return SJ_OK;
}

int sj_append(SjValue* array, SjValue item) {
    void* items = array->items;
    if (grow(&items, &array->capacity, array->count, sizeof(SjValue))) {
        sj_free(&item);
        return SJ_NOMEM;
    }
    array->items = (SjValue*)items;
    array->items[array->count++] = item;
    return SJ_OK;
}

SjValue* sj_get(const SjValue* object, const char* key, size_t key_length) {
    uint32_t i;
    if (!object || object->kind != SJ_OBJECT) return NULL;
    for (i = 0; i < object->count; ++i)
        if (object->members[i].key_length == key_length && !memcmp(sj_key(&object->members[i]), key, key_length))
            return &object->members[i].value;
    return NULL;
}

int sj_set(SjValue* object, const char* key, size_t key_length, SjValue value) {
    SjValue* existing = sj_get(object, key, key_length);
    if (existing) {
        sj_free(existing);
        *existing = value;
        return SJ_OK;
    }
    return sj_push(object, key, key_length, value);
}

int sj_push(SjValue* object, const char* key, size_t key_length, SjValue value) {
    void* members = object->members;
    SjMember* m;
    if (key_length > 0xffffffffu || grow(&members, &object->capacity, object->count, sizeof(SjMember))) {
        sj_free(&value);
        return SJ_NOMEM;
    }
    object->members = (SjMember*)members;
    m = &object->members[object->count];
    if (key_length < 16) {
        memcpy(m->key.local, key, key_length);
        m->key.local[key_length] = 0;
    } else if (!(m->key.heap = copy_text(key, key_length))) {
        sj_free(&value);
        return SJ_NOMEM;
    }
    m->key_length = (uint32_t)key_length;
    m->value = value;
    ++object->count;
    return SJ_OK;
}

int sj_remove(SjValue* object, const char* key, size_t key_length) {
    uint32_t i;
    if (!object || object->kind != SJ_OBJECT) return 0;
    for (i = 0; i < object->count; ++i)
        if (object->members[i].key_length == key_length && !memcmp(sj_key(&object->members[i]), key, key_length)) {
            free_key(&object->members[i]);
            sj_free(&object->members[i].value);
            memmove(&object->members[i], &object->members[i + 1], (object->count - i - 1) * sizeof(SjMember));
            --object->count;
            return 1;
        }
    return 0;
}

int sj_copy(const SjValue* v, SjValue* out) {
    uint32_t i;
    switch (v->kind) {
    case SJ_STRING:
        return sj_string(out, v->text, v->length);
    case SJ_INT:
        if (!v->big) break;
        if (sj_string(out, v->text, v->length)) return SJ_NOMEM;
        out->kind = SJ_INT;
        out->big = 1;
        return SJ_OK;
    case SJ_ARRAY:
        *out = sj_array();
        for (i = 0; i < v->count; ++i) {
            SjValue item;
            if (sj_copy(&v->items[i], &item) || sj_append(out, item)) { sj_free(out); return SJ_NOMEM; }
        }
        return SJ_OK;
    case SJ_OBJECT:
        *out = sj_object();
        for (i = 0; i < v->count; ++i) {
            SjValue item;
            const SjMember* m = &v->members[i];
            if (sj_copy(&m->value, &item) || sj_push(out, sj_key(m), m->key_length, item)) { sj_free(out); return SJ_NOMEM; }
        }
        return SJ_OK;
    default:
        break;
    }
    *out = *v;   /* scalars without storage */
    return SJ_OK;
}

/* Python's exact int == float. */
static int int_equals_float(const SjValue* i, double f) {
    char digits[24], text[400];
    size_t length;
    const char* own;
    if (!isfinite(f) || f != floor(f)) return 0;
    if (!i->big) return f >= -9223372036854775808.0 && f < 9223372036854775808.0 && (long long)f == i->integer;
    if (fabs(f) < 9e18) return 0;
    own = sj_int_digits(i, digits, &length);
    snprintf(text, sizeof text, "%.0f", f);   /* integral doubles print exactly */
    return strlen(text) == length && !memcmp(text, own, length);
}

static int as_int(const SjValue* v, SjValue* out) {   /* bool / int as an SJ_INT view */
    if (v->kind == SJ_TRUE || v->kind == SJ_FALSE) {
        *out = sj_int(v->kind == SJ_TRUE);
        return 1;
    }
    if (v->kind == SJ_INT) {
        *out = *v;
        return 1;
    }
    return 0;
}

int sj_equal(const SjValue* a, const SjValue* b) {
    SjValue x, y;
    uint32_t i;
    const int ia = as_int(a, &x), ib = as_int(b, &y);
    if (ia && ib) {
        if (x.big != y.big) return 0;
        return x.big ? x.length == y.length && !memcmp(x.text, y.text, x.length) : x.integer == y.integer;
    }
    if (ia && b->kind == SJ_FLOAT) return int_equals_float(&x, b->number);
    if (ib && a->kind == SJ_FLOAT) return int_equals_float(&y, a->number);
    if (a->kind != b->kind) return 0;
    switch (a->kind) {
    case SJ_NULL: return 1;
    case SJ_FLOAT: return a->number == b->number;
    case SJ_STRING: return a->length == b->length && !memcmp(a->text, b->text, a->length);
    case SJ_ARRAY:
        if (a->count != b->count) return 0;
        for (i = 0; i < a->count; ++i)
            if (!sj_equal(&a->items[i], &b->items[i])) return 0;
        return 1;
    case SJ_OBJECT:
        if (a->count != b->count) return 0;
        for (i = 0; i < a->count; ++i) {
            const SjValue* other = sj_get(b, sj_key(&a->members[i]), a->members[i].key_length);
            if (!other || !sj_equal(&a->members[i].value, other)) return 0;
        }
        return 1;
    default: return 0;
    }
}

/* ---- reading ------------------------------------------------------------------------------------- */
typedef struct {
    const unsigned char* s;
    size_t n, at;
} Reader;

static void skip(Reader* r) {
    while (r->at < r->n && (r->s[r->at] == ' ' || r->s[r->at] == '\t' || r->s[r->at] == '\n' || r->s[r->at] == '\r')) ++r->at;
}

static int literal(Reader* r, const char* word) {
    const size_t length = strlen(word);
    if (r->n - r->at < length || memcmp(r->s + r->at, word, length)) return 0;
    r->at += length;
    return 1;
}

/* Strict UTF-8 (what Python's decoder accepts): byte length of the sequence at s[0], 0 when invalid. */
static size_t utf8_sequence(const unsigned char* s, size_t left) {
    const unsigned c = s[0];
    if (c < 0x80) return 1;
    if (c >= 0xc2 && c <= 0xdf) return left >= 2 && (s[1] & 0xc0) == 0x80 ? 2 : 0;
    if (c >= 0xe0 && c <= 0xef) {
        if (left < 3 || (s[1] & 0xc0) != 0x80 || (s[2] & 0xc0) != 0x80) return 0;
        if (c == 0xe0 && s[1] < 0xa0) return 0;   /* overlong */
        if (c == 0xed && s[1] > 0x9f) return 0;   /* encoded surrogate */
        return 3;
    }
    if (c >= 0xf0 && c <= 0xf4) {
        if (left < 4 || (s[1] & 0xc0) != 0x80 || (s[2] & 0xc0) != 0x80 || (s[3] & 0xc0) != 0x80) return 0;
        if (c == 0xf0 && s[1] < 0x90) return 0;
        if (c == 0xf4 && s[1] > 0x8f) return 0;
        return 4;
    }
    return 0;
}

static int hex4(const unsigned char* p, unsigned* out) {
    unsigned v = 0;
    int i;
    for (i = 0; i < 4; ++i) {
        const unsigned c = p[i];
        v <<= 4;
        if (c >= '0' && c <= '9') v |= c - '0';
        else if (c >= 'a' && c <= 'f') v |= c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') v |= c - 'A' + 10;
        else return 0;
    }
    *out = v;
    return 1;
}

static int put(SjBuffer* b, const void* data, size_t length) {
    if (b->length + length + 1 > b->capacity) {
        size_t wanted = b->capacity ? b->capacity : 64;
        char* bigger;
        while (wanted < b->length + length + 1) wanted *= 2;
        if (!(bigger = (char*)realloc(b->data, wanted))) return SJ_NOMEM;
        b->data = bigger;
        b->capacity = wanted;
    }
    memcpy(b->data + b->length, data, length);
    b->length += length;
    b->data[b->length] = 0;
    return SJ_OK;
}

static int put_code_point(SjBuffer* b, unsigned c) {   /* WTF-8: lone surrogates as 3 bytes */
    unsigned char u[4];
    size_t n;
    if (c < 0x80) u[0] = (unsigned char)c, n = 1;
    else if (c < 0x800) u[0] = (unsigned char)(0xc0 | c >> 6), u[1] = (unsigned char)(0x80 | (c & 63)), n = 2;
    else if (c < 0x10000)
        u[0] = (unsigned char)(0xe0 | c >> 12), u[1] = (unsigned char)(0x80 | ((c >> 6) & 63)),
        u[2] = (unsigned char)(0x80 | (c & 63)), n = 3;
    else
        u[0] = (unsigned char)(0xf0 | c >> 18), u[1] = (unsigned char)(0x80 | ((c >> 12) & 63)),
        u[2] = (unsigned char)(0x80 | ((c >> 6) & 63)), u[3] = (unsigned char)(0x80 | (c & 63)), n = 4;
    return put(b, u, n);
}

/* After the opening quote: the decoded text in out (reused across calls). */
static int read_string(Reader* r, SjBuffer* out) {
    out->length = 0;
    if (put(out, "", 0)) return SJ_NOMEM;
    while (r->at < r->n) {
        const unsigned c = r->s[r->at];
        if (c == '"') {
            ++r->at;
            return SJ_OK;
        }
        if (c < 0x20) return SJ_REFERENCE;
        if (c == '\\') {
            unsigned code, low;
            if (r->n - r->at < 2) return SJ_REFERENCE;
            switch (r->s[r->at + 1]) {
            case '"': code = '"'; break;
            case '\\': code = '\\'; break;
            case '/': code = '/'; break;
            case 'b': code = 8; break;
            case 'f': code = 12; break;
            case 'n': code = 10; break;
            case 'r': code = 13; break;
            case 't': code = 9; break;
            case 'u':
                if (r->n - r->at < 6 || !hex4(r->s + r->at + 2, &code)) return SJ_REFERENCE;
                r->at += 6;
                if (code >= 0xd800 && code <= 0xdbff && r->n - r->at >= 6 && r->s[r->at] == '\\' &&
                    r->s[r->at + 1] == 'u' && hex4(r->s + r->at + 2, &low) && low >= 0xdc00 && low <= 0xdfff) {
                    code = 0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00);
                    r->at += 6;
                }
                if (put_code_point(out, code)) return SJ_NOMEM;
                continue;
            default: return SJ_REFERENCE;
            }
            r->at += 2;
            if (put_code_point(out, code)) return SJ_NOMEM;
            continue;
        }
        {
            /* a run of plain characters at once */
            size_t start = r->at, length;
            while (r->at < r->n) {
                const unsigned d = r->s[r->at];
                if (d == '"' || d == '\\' || d < 0x20) break;
                if (!(length = utf8_sequence(r->s + r->at, r->n - r->at))) return SJ_REFERENCE;
                r->at += length;
            }
            if (put(out, r->s + start, r->at - start)) return SJ_NOMEM;
        }
    }
    return SJ_REFERENCE;
}

static int digit(const Reader* r, size_t at) { return at < r->n && r->s[at] >= '0' && r->s[at] <= '9'; }

static int read_number(Reader* r, SjValue* out) {
    const size_t start = r->at;
    size_t at = r->at;
    int is_float = 0;
    char text[512];
    if (at < r->n && r->s[at] == '-') ++at;
    if (!digit(r, at)) return SJ_REFERENCE;
    if (r->s[at] == '0') ++at;
    else while (digit(r, at)) ++at;
    if (at < r->n && r->s[at] == '.' && digit(r, at + 1)) {
        is_float = 1;
        ++at;
        while (digit(r, at)) ++at;
    }
    if (at < r->n && (r->s[at] == 'e' || r->s[at] == 'E')) {
        size_t e = at + 1;
        if (e < r->n && (r->s[e] == '+' || r->s[e] == '-')) ++e;
        if (digit(r, e)) {
            is_float = 1;
            at = e;
            while (digit(r, at)) ++at;
        }
    }
    r->at = at;
    if (!is_float) {
        if (at - start - (r->s[start] == '-') > SJ_MAX_INT_DIGITS) return SJ_REFERENCE;
        return sj_int_text(out, (const char*)r->s + start, at - start);
    }
    if (at - start >= sizeof text) {   /* a very long float literal: json.loads decides */
        char* copy = copy_text((const char*)r->s + start, at - start);
        if (!copy) return SJ_NOMEM;
        *out = sj_float(strtod(copy, NULL));
        free(copy);
        return SJ_OK;
    }
    memcpy(text, r->s + start, at - start);
    text[at - start] = 0;
    *out = sj_float(strtod(text, NULL));
    return SJ_OK;
}

static int key_order(void* context, const void* a, const void* b) {   /* qsort_s (MSVC argument order) */
    const SjMember* members = (const SjMember*)context;
    const SjMember *x = &members[*(const uint32_t*)a], *y = &members[*(const uint32_t*)b];
    const size_t n = x->key_length < y->key_length ? x->key_length : y->key_length;
    const int c = memcmp(sj_key(x), sj_key(y), n);   /* UTF-8 (and WTF-8) byte order is code point order */
    return c ? c : (x->key_length > y->key_length) - (x->key_length < y->key_length);
}

static uint32_t* key_order_of(const SjValue* object) {
    uint32_t i, *order = (uint32_t*)malloc((size_t)object->count * sizeof(uint32_t));
    if (!order) return NULL;
    for (i = 0; i < object->count; ++i) order[i] = i;
    qsort_s(order, object->count, sizeof(uint32_t), key_order, (void*)object->members);
    return order;
}

/* A repeated key (Python keeps the first place with the last value): left to json.loads. */
static int repeated_keys(const SjValue* object) {
    uint32_t i, *order;
    int repeated = 0;
    if (object->count < 2) return 0;
    if (!(order = key_order_of(object))) return -1;
    for (i = 1; i < object->count && !repeated; ++i)
        repeated = !key_order((void*)object->members, &order[i - 1], &order[i]);
    free(order);
    return repeated;
}

static int read_value(Reader* r, SjValue* out, int depth, SjBuffer* scratch) {
    int error;
    *out = sj_null();
    if (depth > SJ_MAX_DEPTH) return SJ_REFERENCE;
    skip(r);
    if (r->at >= r->n) return SJ_REFERENCE;
    switch (r->s[r->at]) {
    case '"':
        ++r->at;
        if ((error = read_string(r, scratch))) return error;
        return sj_string(out, scratch->data, scratch->length);
    case '{':
        *out = sj_object();
        ++r->at;
        skip(r);
        if (r->at < r->n && r->s[r->at] == '}') { ++r->at; return SJ_OK; }
        for (;;) {
            SjValue item;
            char small[16], *key;
            size_t key_length;
            skip(r);
            if (r->at >= r->n || r->s[r->at] != '"') { error = SJ_REFERENCE; break; }
            ++r->at;
            if ((error = read_string(r, scratch))) break;
            key_length = scratch->length;
            key = key_length < sizeof small ? small : copy_text(scratch->data, key_length);
            if (!key) { error = SJ_NOMEM; break; }
            if (key == small) memcpy(small, scratch->data, key_length + 1);
            skip(r);
            if (r->at >= r->n || r->s[r->at] != ':') error = SJ_REFERENCE;
            else {
                ++r->at;
                if (!(error = read_value(r, &item, depth + 1, scratch))) error = sj_push(out, key, key_length, item);
            }
            if (key != small) free(key);
            if (error) break;
            skip(r);
            if (r->at < r->n && r->s[r->at] == ',') { ++r->at; continue; }
            if (r->at < r->n && r->s[r->at] == '}') {
                const int repeated = repeated_keys(out);
                ++r->at;
                if (!repeated) return SJ_OK;
                error = repeated < 0 ? SJ_NOMEM : SJ_REFERENCE;
                break;
            }
            error = SJ_REFERENCE;
            break;
        }
        sj_free(out);
        return error;
    case '[':
        *out = sj_array();
        ++r->at;
        skip(r);
        if (r->at < r->n && r->s[r->at] == ']') { ++r->at; return SJ_OK; }
        for (;;) {
            SjValue item;
            if ((error = read_value(r, &item, depth + 1, scratch)) || (error = sj_append(out, item))) break;
            skip(r);
            if (r->at < r->n && r->s[r->at] == ',') { ++r->at; continue; }
            if (r->at < r->n && r->s[r->at] == ']') { ++r->at; return SJ_OK; }
            error = SJ_REFERENCE;
            break;
        }
        sj_free(out);
        return error;
    case 't': if (literal(r, "true")) { *out = sj_bool(1); return SJ_OK; } return SJ_REFERENCE;
    case 'f': if (literal(r, "false")) { *out = sj_bool(0); return SJ_OK; } return SJ_REFERENCE;
    case 'n': if (literal(r, "null")) return SJ_OK; return SJ_REFERENCE;
    case 'N': if (literal(r, "NaN")) { *out = sj_float(NAN); return SJ_OK; } return SJ_REFERENCE;
    case 'I': if (literal(r, "Infinity")) { *out = sj_float(HUGE_VAL); return SJ_OK; } return SJ_REFERENCE;
    case '-':
        if (literal(r, "-Infinity")) { *out = sj_float(-HUGE_VAL); return SJ_OK; }
        return read_number(r, out);
    default:
        return read_number(r, out);
    }
}

int sj_parse(const char* data, size_t length, SjValue* out) {
    Reader r = {(const unsigned char*)data, length, 0};
    SjBuffer scratch = {0, 0, 0};
    int error = read_value(&r, out, 0, &scratch);
    sj_buffer_free(&scratch);
    if (!error) {
        skip(&r);
        if (r.at != r.n) error = SJ_REFERENCE;
    }
    if (error) sj_free(out);
    return error;
}

/* ---- writing ------------------------------------------------------------------------------------- */
size_t sj_float_text(double value, char out[32]) {
    char sci[40], digits[20];
    int precision, exponent, decpt, n = 0, i;
    size_t count = 0;
    if (isnan(value)) return (size_t)snprintf(out, 32, "NaN");
    if (isinf(value)) return (size_t)snprintf(out, 32, value > 0 ? "Infinity" : "-Infinity");
    if (value == 0) return (size_t)snprintf(out, 32, signbit(value) ? "-0.0" : "0.0");
    /* Shortest digits that read back as the same double (Python repr), from correctly rounded %e. */
    for (precision = 1; precision <= 17; ++precision) {
        snprintf(sci, sizeof sci, "%.*e", precision - 1, value);
        if (strtod(sci, NULL) == value) break;
    }
    {
        const char* p = sci;
        if (*p == '-') out[n++] = '-', ++p;
        for (; *p && *p != 'e'; ++p)
            if (*p != '.') digits[count++] = *p;
        exponent = (int)strtol(p + 1, NULL, 10);
    }
    while (count > 1 && digits[count - 1] == '0') --count;
    decpt = exponent + 1;
    if (decpt <= -4 || decpt > 16) {
        out[n++] = digits[0];
        if (count > 1) {
            out[n++] = '.';
            for (i = 1; i < (int)count; ++i) out[n++] = digits[i];
        }
        n += snprintf(out + n, 32 - (size_t)n, "e%c%02d", exponent < 0 ? '-' : '+', exponent < 0 ? -exponent : exponent);
    } else if (decpt <= 0) {
        out[n++] = '0';
        out[n++] = '.';
        for (i = 0; i < -decpt; ++i) out[n++] = '0';
        for (i = 0; i < (int)count; ++i) out[n++] = digits[i];
    } else {
        for (i = 0; i < decpt; ++i) out[n++] = i < (int)count ? digits[i] : '0';
        out[n++] = '.';
        if (decpt < (int)count)
            for (i = decpt; i < (int)count; ++i) out[n++] = digits[i];
        else
            out[n++] = '0';
    }
    out[n] = 0;
    return (size_t)n;
}

typedef struct {
    SjBuffer* out;
    int indent, sort_keys, crlf;
} Writer;

static int put_string(Writer* w, const char* text, size_t length) {
    static const char hex[] = "0123456789abcdef";
    size_t i, run = 0;
    if (put(w->out, "\"", 1)) return SJ_NOMEM;
    for (i = 0; i < length; ++i) {
        const unsigned char c = (unsigned char)text[i];
        const char* escape = NULL;
        char u[7];
        if (c == 0xed && i + 1 < length && (unsigned char)text[i + 1] >= 0xa0) return SJ_REFERENCE;   /* lone surrogate */
        if (c == '"') escape = "\\\"";
        else if (c == '\\') escape = "\\\\";
        else if (c == '\n') escape = "\\n";
        else if (c == '\r') escape = "\\r";
        else if (c == '\t') escape = "\\t";
        else if (c == 8) escape = "\\b";
        else if (c == 12) escape = "\\f";
        else if (c < 0x20) {
            u[0] = '\\', u[1] = 'u', u[2] = '0', u[3] = '0', u[4] = hex[c >> 4], u[5] = hex[c & 15], u[6] = 0;
            escape = u;
        }
        if (escape) {
            if ((run && put(w->out, text + i - run, run)) || put(w->out, escape, strlen(escape))) return SJ_NOMEM;
            run = 0;
        } else {
            ++run;
        }
    }
    if ((run && put(w->out, text + length - run, run)) || put(w->out, "\"", 1)) return SJ_NOMEM;
    return SJ_OK;
}

static int newline(Writer* w, int depth) {
    int i;
    if (put(w->out, w->crlf ? "\r\n" : "\n", w->crlf ? 2 : 1)) return SJ_NOMEM;
    for (i = 0; i < w->indent * depth; ++i)
        if (put(w->out, " ", 1)) return SJ_NOMEM;
    return SJ_OK;
}

static int write_value(Writer* w, const SjValue* v, int depth) {
    char number[32];
    const char* digits;
    size_t length;
    uint32_t i, *order = NULL;
    int error = SJ_OK;
    switch (v->kind) {
    case SJ_NULL: return put(w->out, "null", 4);
    case SJ_TRUE: return put(w->out, "true", 4);
    case SJ_FALSE: return put(w->out, "false", 5);
    case SJ_INT:
        digits = sj_int_digits(v, number, &length);
        return put(w->out, digits, length);
    case SJ_FLOAT: return put(w->out, number, sj_float_text(v->number, number));
    case SJ_STRING: return put_string(w, v->text, v->length);
    case SJ_ARRAY:
        if (!v->count) return put(w->out, "[]", 2);
        if (put(w->out, "[", 1)) return SJ_NOMEM;
        for (i = 0; i < v->count && !error; ++i) {
            if (i) error = w->indent == SJ_COMPACT ? put(w->out, ", ", 2) : put(w->out, ",", 1);
            if (!error && w->indent >= 0) error = newline(w, depth + 1);
            if (!error) error = write_value(w, &v->items[i], depth + 1);
        }
        if (!error && w->indent >= 0) error = newline(w, depth);
        return error ? error : put(w->out, "]", 1);
    case SJ_OBJECT:
        if (!v->count) return put(w->out, "{}", 2);
        if (w->sort_keys && !(order = key_order_of(v))) return SJ_NOMEM;
        if (put(w->out, "{", 1)) error = SJ_NOMEM;
        for (i = 0; i < v->count && !error; ++i) {
            const SjMember* m = &v->members[order ? order[i] : i];
            if (i) error = w->indent == SJ_COMPACT ? put(w->out, ", ", 2) : put(w->out, ",", 1);
            if (!error && w->indent >= 0) error = newline(w, depth + 1);
            if (!error) error = put_string(w, sj_key(m), m->key_length);
            if (!error) error = w->indent == SJ_TIGHT ? put(w->out, ":", 1) : put(w->out, ": ", 2);
            if (!error) error = write_value(w, &m->value, depth + 1);
        }
        free(order);
        if (!error && w->indent >= 0) error = newline(w, depth);
        return error ? error : put(w->out, "}", 1);
    default: return SJ_REFERENCE;
    }
}

int sj_append_raw(SjBuffer* out, const char* text, size_t length) { return put(out, text, length); }

int sj_append_string(SjBuffer* out, const char* text, size_t length) {
    Writer w = {out, SJ_COMPACT, 0, 0};
    return put_string(&w, text, length);
}

int sj_append_value(SjBuffer* out, const SjValue* value, int indent, int sort_keys, int crlf) {
    Writer w = {out, indent, sort_keys, crlf};
    return write_value(&w, value, 0);
}

int sj_write(const SjValue* value, int indent, int sort_keys, int crlf, SjBuffer* out) {
    Writer w = {out, indent, sort_keys, crlf};
    int error;
    out->length = 0;
    if ((error = put(out, "", 0)) || (error = write_value(&w, value, 0))) {
        sj_buffer_free(out);
        return error;
    }
    return SJ_OK;
}
