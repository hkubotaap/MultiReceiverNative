/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Profile TOML line editing (see settings_toml.h). */
#include "settings_toml.h"
#include "settings_store.h"
#include "settings_text.h"
#include <stdlib.h>
#include <string.h>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

typedef struct {
    const char* text;
    size_t length;
} Line;

typedef struct {
    Line* lines;
    size_t count, capacity;
    char** owned;   /* lines made by the edits */
    size_t owned_count, owned_capacity;
} Lines;

static int add_owned(Lines* l, char* text) {
    if (l->owned_count == l->owned_capacity) {
        const size_t wanted = l->owned_capacity ? l->owned_capacity * 2 : 8;
        char** bigger = (char**)realloc(l->owned, wanted * sizeof(char*));
        if (!bigger) return SJ_NOMEM;
        l->owned = bigger;
        l->owned_capacity = wanted;
    }
    l->owned[l->owned_count++] = text;
    return SJ_OK;
}

static int insert(Lines* l, size_t at, const char* text, size_t length) {
    if (l->count == l->capacity) {
        const size_t wanted = l->capacity ? l->capacity * 2 : 32;
        Line* bigger = (Line*)realloc(l->lines, wanted * sizeof(Line));
        if (!bigger) return SJ_NOMEM;
        l->lines = bigger;
        l->capacity = wanted;
    }
    memmove(&l->lines[at + 1], &l->lines[at], (l->count - at) * sizeof(Line));
    l->lines[at].text = text;
    l->lines[at].length = length;
    ++l->count;
    return SJ_OK;
}

static void erase(Lines* l, size_t at) {
    memmove(&l->lines[at], &l->lines[at + 1], (l->count - at - 1) * sizeof(Line));
    --l->count;
}

/* str.splitlines() */
static int split(Lines* l, const char* text, size_t length) {
    size_t start = 0, at = 0, size;
    while (at < length) {
        if ((size = t98_line_break_at(text, length, at))) {
            if (insert(l, l->count, text + start, at - start)) return SJ_NOMEM;
            at += size;
            start = at;
        } else {
            ++at;
        }
    }
    if (start < length && insert(l, l->count, text + start, length - start)) return SJ_NOMEM;
    return SJ_OK;
}

static void stripped(const Line* line, const char** text, size_t* length) {
    size_t first, last;
    t98_strip(line->text, line->length, &first, &last);
    *text = line->text + first;
    *length = last - first;
}

static int equals(const char* a, size_t n, const char* b) { return strlen(b) == n && !memcmp(a, b, n); }

static int is_key_line(const Line* line, const char* key) {
    const char *s, *eq;
    size_t n, first, last;
    stripped(line, &s, &n);
    if (!n || s[0] == '#') return 0;
    eq = (const char*)memchr(s, '=', n);
    if (!eq) return equals("", 0, key);   /* name "" when there is no "=" */
    t98_strip(s, (size_t)(eq - s), &first, &last);
    return equals(s + first, last - first, key);
}

/* "key = value" as an owned line. */
static int key_line(Lines* l, const char* key, const char* value, Line* out) {
    const size_t nk = strlen(key), nv = strlen(value);
    char* text = (char*)malloc(nk + nv + 4);
    if (!text) return SJ_NOMEM;
    memcpy(text, key, nk);
    memcpy(text + nk, " = ", 3);
    memcpy(text + nk + 3, value, nv + 1);
    if (add_owned(l, text)) {
        free(text);
        return SJ_NOMEM;
    }
    out->text = text;
    out->length = nk + nv + 3;
    return SJ_OK;
}

static int apply(Lines* l, const T98TomlEdit* e) {
    const size_t ns = strlen(e->section);
    char* header = (char*)malloc(ns + 3);
    size_t i, start = (size_t)-1, end = l->count, key_index = (size_t)-1;
    int error = SJ_OK;
    Line line;
    if (!header) return SJ_NOMEM;
    header[0] = '[';
    memcpy(header + 1, e->section, ns);
    header[ns + 1] = ']';
    header[ns + 2] = 0;
    for (i = 0; i < l->count; ++i) {
        const char* s;
        size_t n;
        stripped(&l->lines[i], &s, &n);
        if (equals(s, n, header)) {
            size_t later;
            start = i;
            for (later = i + 1; later < l->count; ++later) {
                stripped(&l->lines[later], &s, &n);
                if (n && s[0] == '[') {
                    end = later;
                    break;
                }
            }
            break;
        }
    }
    if (start != (size_t)-1) {
        for (i = start + 1; i < end; ++i)
            if (is_key_line(&l->lines[i], e->key)) {
                key_index = i;
                break;
            }
        if (!e->value) {
            if (key_index != (size_t)-1) erase(l, key_index);
        } else if (!(error = key_line(l, e->key, e->value, &line))) {
            if (key_index != (size_t)-1) l->lines[key_index] = line;
            else error = insert(l, start + 1, line.text, line.length);
        }
    } else if (e->value) {
        if (l->count) {
            const char* s;
            size_t n;
            stripped(&l->lines[l->count - 1], &s, &n);
            if (n) error = insert(l, l->count, "", 0);
        }
        if (!error && !(error = add_owned(l, header))) {
            header = NULL;   /* now owned by the lines */
            error = insert(l, l->count, l->owned[l->owned_count - 1], ns + 2);
        }
        if (!error && !(error = key_line(l, e->key, e->value, &line))) error = insert(l, l->count, line.text, line.length);
    }
    free(header);
    return error;
}

int t98_toml_set(const char* text, size_t length, const T98TomlEdit* edits, size_t count, SjBuffer* out) {
    Lines l;
    size_t i;
    int error;
    memset(&l, 0, sizeof l);
    out->length = 0;
    error = split(&l, text, length);
    for (i = 0; !error && i < count; ++i) {
        /* Between edits the reference joined the lines with "\n" plus a final "\n" and split them again: the
         * same lines, except that no lines come back as one empty line ("\n".splitlines() == [""]). */
        if (i && !l.count) error = insert(&l, 0, "", 0);
        if (!error) error = apply(&l, &edits[i]);
    }
    if (!error) {
        size_t total = 1;
        for (i = 0; i < l.count; ++i) total += l.lines[i].length + 1;
        free(out->data);
        if (!(out->data = (char*)malloc(total + 1))) {
            error = SJ_NOMEM;
            out->capacity = 0;
        } else {
            out->capacity = total + 1;
            for (i = 0; i < l.count; ++i) {
                if (i) out->data[out->length++] = '\n';
                memcpy(out->data + out->length, l.lines[i].text, l.lines[i].length);
                out->length += l.lines[i].length;
            }
            out->data[out->length++] = '\n';
            out->data[out->length] = 0;
        }
    }
    for (i = 0; i < l.owned_count; ++i) free(l.owned[i]);
    free(l.owned);
    free(l.lines);
    return error;
}

/* Strict UTF-8 as Python decodes it (no overlongs, surrogates or code points past U+10FFFF). */
static int valid_utf8(const unsigned char* s, size_t n) {
    size_t i = 0;
    while (i < n) {
        const unsigned c = s[i];
        size_t need;
        if (c < 0x80) { ++i; continue; }
        if (c >= 0xc2 && c <= 0xdf) need = 1;
        else if (c >= 0xe0 && c <= 0xef) need = 2;
        else if (c >= 0xf0 && c <= 0xf4) need = 3;
        else return 0;
        if (n - i <= need) return 0;
        for (size_t k = 1; k <= need; ++k)
            if ((s[i + k] & 0xc0) != 0x80) return 0;
        if ((c == 0xe0 && s[i + 1] < 0xa0) || (c == 0xed && s[i + 1] > 0x9f) || (c == 0xf0 && s[i + 1] < 0x90) ||
            (c == 0xf4 && s[i + 1] > 0x8f))
            return 0;
        i += need + 1;
    }
    return 1;
}

long t98_toml_edit_file(const wchar_t* path, const T98TomlEdit* edits, size_t count, int crlf, int* stage) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL, NULL);
    LARGE_INTEGER size;
    char *raw = NULL, *text = NULL;
    size_t n = 0, i, m = 0;
    SjBuffer edited = {0, 0, 0};
    long error = 0;
    *stage = 1;
    if (file == INVALID_HANDLE_VALUE) return (long)GetLastError();
    if (!GetFileSizeEx(file, &size) || size.QuadPart > 0x40000000) {
        error = size.QuadPart > 0x40000000 ? ERROR_NOT_ENOUGH_MEMORY : (long)GetLastError();
    } else if (!(raw = (char*)malloc((size_t)size.QuadPart + 1))) {
        error = ERROR_NOT_ENOUGH_MEMORY;
    } else {
        DWORD got = 0;
        while (n < (size_t)size.QuadPart && ReadFile(file, raw + n, (DWORD)((size_t)size.QuadPart - n), &got, NULL) && got)
            n += got;
        if (n < (size_t)size.QuadPart) error = (long)GetLastError();
    }
    CloseHandle(file);
    if (!error && !valid_utf8((const unsigned char*)raw, n)) error = -1;
    /* universal newlines: "\r\n" and "\r" read as "\n" */
    if (!error && !(text = (char*)malloc(n + 1))) error = ERROR_NOT_ENOUGH_MEMORY;
    for (i = 0; !error && i < n; ++i) {
        if (raw[i] == '\r') {
            text[m++] = '\n';
            if (i + 1 < n && raw[i + 1] == '\n') ++i;
        } else {
            text[m++] = raw[i];
        }
    }
    free(raw);
    if (!error && t98_toml_set(text, m, edits, count, &edited)) error = ERROR_NOT_ENOUGH_MEMORY;
    free(text);
    if (!error) {
        SjBuffer out = {0, 0, 0};
        *stage = 2;
        if (crlf) {
            if (!(out.data = (char*)malloc(edited.length * 2 + 1))) error = ERROR_NOT_ENOUGH_MEMORY;
            for (i = 0; !error && i < edited.length; ++i) {
                if (edited.data[i] == '\n') out.data[out.length++] = '\r';
                out.data[out.length++] = edited.data[i];
            }
        }
        if (!error) error = (long)t98s_write_file(path, crlf ? out.data : edited.data, crlf ? out.length : edited.length);
        free(out.data);
    }
    sj_buffer_free(&edited);
    return error;
}
