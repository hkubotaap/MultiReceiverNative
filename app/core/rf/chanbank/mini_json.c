/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* A small JSON reader for the RF program's pipeline plan (rf_backend_main.c): objects, arrays, numbers, strings
 * (escapes incl. \uXXXX as UTF-8), true/false/null. Numbers go through strtod, so a float printed by Python's repr
 * comes back as the same double. */
#include "mini_json.h"

#include <stdlib.h>
#include <string.h>

typedef struct {
    const char *p, *end;
    int failed;
} Parser;

static void skip(Parser *s) {
    while (s->p < s->end && (*s->p == ' ' || *s->p == '\n' || *s->p == '\r' || *s->p == '\t')) ++s->p;
}

static Json *node(JsonType type) {
    Json *j = (Json *)calloc(1, sizeof(Json));
    if (j) j->type = type;
    return j;
}

static Json *value(Parser *s);

static int put_utf8(char *out, unsigned code) {
    if (code < 0x80) return out[0] = (char)code, 1;
    if (code < 0x800) return out[0] = (char)(0xc0 | code >> 6), out[1] = (char)(0x80 | (code & 0x3f)), 2;
    if (code < 0x10000)
        return out[0] = (char)(0xe0 | code >> 12), out[1] = (char)(0x80 | ((code >> 6) & 0x3f)),
               out[2] = (char)(0x80 | (code & 0x3f)), 3;
    out[0] = (char)(0xf0 | code >> 18), out[1] = (char)(0x80 | ((code >> 12) & 0x3f));
    out[2] = (char)(0x80 | ((code >> 6) & 0x3f)), out[3] = (char)(0x80 | (code & 0x3f));
    return 4;
}

static unsigned hex4(const char *p) {
    char digits[5];
    memcpy(digits, p, 4);
    digits[4] = 0;
    return (unsigned)strtoul(digits, NULL, 16);
}

static char *string(Parser *s) {   /* at the opening quote */
    const char *start = ++s->p;
    char *out, *o;
    while (s->p < s->end && *s->p != '"') s->p += *s->p == '\\' ? 2 : 1;
    if (s->p >= s->end || !(out = (char *)malloc((size_t)(s->p - start) * 2 + 4))) return s->failed = 1, NULL;
    for (o = out; start < s->p; ++start) {
        if (*start != '\\') {
            *o++ = *start;
            continue;
        }
        switch (*++start) {
        case 'n': *o++ = '\n'; break;
        case 't': *o++ = '\t'; break;
        case 'r': *o++ = '\r'; break;
        case 'b': *o++ = '\b'; break;
        case 'f': *o++ = '\f'; break;
        case 'u': {
            unsigned code = hex4(start + 1);
            start += 4;
            if (code >= 0xd800 && code < 0xdc00 && start + 6 < s->p && start[1] == '\\' && start[2] == 'u') {
                const unsigned low = hex4(start + 3);
                code = 0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00);
                start += 6;
            }
            o += put_utf8(o, code);
            break;
        }
        default: *o++ = *start;
        }
    }
    *o = 0;
    ++s->p;
    return out;
}

static Json *value(Parser *s) {
    Json *j;
    skip(s);
    if (s->p >= s->end) return s->failed = 1, NULL;
    if (*s->p == '{' || *s->p == '[') {
        const int object = *s->p == '{';
        Json **tail;
        if (!(j = node(object ? JSON_OBJECT : JSON_ARRAY))) return s->failed = 1, NULL;
        tail = &j->child;
        ++s->p;
        skip(s);
        if (s->p < s->end && *s->p == (object ? '}' : ']')) return ++s->p, j;
        for (;;) {
            char *key = NULL;
            Json *item;
            skip(s);
            if (object) {
                if (s->p >= s->end || *s->p != '"' || !(key = string(s))) return s->failed = 1, j;
                skip(s);
                if (s->p >= s->end || *s->p != ':') return free(key), s->failed = 1, j;
                ++s->p;
            }
            if (!(item = value(s))) return free(key), j;
            item->key = key;
            *tail = item;
            tail = &item->next;
            ++j->count;
            skip(s);
            if (s->p < s->end && *s->p == ',') {
                ++s->p;
                continue;
            }
            if (s->p < s->end && *s->p == (object ? '}' : ']')) return ++s->p, j;
            return s->failed = 1, j;
        }
    }
    if (*s->p == '"') {
        if (!(j = node(JSON_STRING))) return s->failed = 1, NULL;
        j->string = string(s);
        return j;
    }
    if (!strncmp(s->p, "true", 4) || !strncmp(s->p, "false", 5)) {
        if (!(j = node(JSON_BOOL))) return s->failed = 1, NULL;
        j->number = *s->p == 't';
        s->p += *s->p == 't' ? 4 : 5;
        return j;
    }
    if (!strncmp(s->p, "null", 4)) {
        s->p += 4;
        return node(JSON_NULL);
    }
    {
        char *after;
        const double number = strtod(s->p, &after);
        if (after == s->p) return s->failed = 1, NULL;
        s->p = after;
        if (!(j = node(JSON_NUMBER))) return s->failed = 1, NULL;
        j->number = number;
        return j;
    }
}

Json *json_parse(const char *text, size_t size) {
    Parser s = {text, text + size, 0};
    Json *root = value(&s);
    if (s.failed) {
        json_free(root);
        return NULL;
    }
    return root;
}

void json_free(Json *j) {
    while (j) {
        Json *next = j->next;
        json_free(j->child);
        free(j->key);
        free(j->string);
        free(j);
        j = next;
    }
}

const Json *json_get(const Json *object, const char *key) {
    const Json *item;
    if (!object || object->type != JSON_OBJECT) return NULL;
    for (item = object->child; item; item = item->next)
        if (item->key && !strcmp(item->key, key)) return item;
    return NULL;
}

double json_number(const Json *j, double fallback) {
    return j && (j->type == JSON_NUMBER || j->type == JSON_BOOL) ? j->number : fallback;
}

/* the numbers of an array as floats (a malloc'ed array of j->count; NULL when not an array of numbers) */
float *json_floats(const Json *j, int *count) {
    float *out;
    const Json *item;
    int i = 0;
    *count = 0;
    if (!j || j->type != JSON_ARRAY || !(out = (float *)malloc((size_t)(j->count ? j->count : 1) * sizeof(float))))
        return NULL;
    for (item = j->child; item; item = item->next) {
        if (item->type != JSON_NUMBER) return free(out), NULL;
        out[i++] = (float)item->number;
    }
    *count = i;
    return out;
}
