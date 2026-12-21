/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The recording key cache (see key_store_cache.h). Path identities follow Python 3.12's ntpath (abspath =
 * GetFullPathNameW, splitroot, relpath without empty components, normcase = invariant lowercase with
 * backslashes), so files written by the Python version keep matching. */
#define _CRT_RAND_S
#include "key_store_cache.h"
#include "key_store.h"
#include "settings_store.h"
#include <stdlib.h>
#include <string.h>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

struct T98KeyCache {
    CRITICAL_SECTION lock;
    wchar_t *path, *directory;
    SjValue records;
};

static wchar_t* copy_wide(const wchar_t* text) {
    const size_t n = wcslen(text);
    wchar_t* out = (wchar_t*)malloc((n + 1) * sizeof(wchar_t));
    if (out) memcpy(out, text, (n + 1) * sizeof(wchar_t));
    return out;
}

T98KeyCache* t98_keycache_open(const wchar_t* path, const wchar_t* directory, SjValue records) {
    T98KeyCache* cache = (T98KeyCache*)calloc(1, sizeof(T98KeyCache));
    if (!cache || !(cache->path = copy_wide(path)) || !(cache->directory = copy_wide(directory))) {
        if (cache) free(cache->path);
        free(cache);
        sj_free(&records);
        return NULL;
    }
    if (records.kind != SJ_OBJECT) {
        sj_free(&records);
        records = sj_object();
    }
    cache->records = records;
    InitializeCriticalSection(&cache->lock);
    return cache;
}

int t98_keycache_open_file(const wchar_t* path, const wchar_t* directory, T98KeyCache** out) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    SjValue document = sj_null(), records = sj_object();
    int status = SJ_OK;
    *out = NULL;
    if (file != INVALID_HANDLE_VALUE) {   /* an unreadable file starts empty, as OSError did */
        LARGE_INTEGER size;
        char* data = NULL;
        size_t n = 0;
        DWORD got;
        int read_ok = GetFileSizeEx(file, &size) && size.QuadPart < 0x40000000 &&
                      (data = (char*)malloc((size_t)size.QuadPart + 1)) != NULL;
        while (read_ok && n < (size_t)size.QuadPart) {
            if (!ReadFile(file, data + n, (DWORD)((size_t)size.QuadPart - n), &got, NULL) || !got) read_ok = 0;
            else n += got;
        }
        CloseHandle(file);
        if (read_ok && (status = sj_parse(data, n, &document)) == SJ_OK) {
            /* data["records"] if data.get("version") in (1, 2) and isinstance(data["records"], dict) */
            const SjValue one = sj_int(1), two = sj_int(2);
            SjValue* version = sj_get(&document, "version", 7);
            SjValue* stored = sj_get(&document, "records", 7);
            if (document.kind == SJ_OBJECT && version && (sj_equal(version, &one) || sj_equal(version, &two)) &&
                stored && stored->kind == SJ_OBJECT) {
                sj_free(&records);
                records = *stored;
                *stored = sj_null();
            }
        }
        free(data);
        sj_free(&document);
        if (status == SJ_REFERENCE) {   /* json.loads decides (and may still read it) */
            sj_free(&records);
            return SJ_REFERENCE;
        }
        if (status) {
            sj_free(&records);
            return status;
        }
    }
    *out = t98_keycache_open(path, directory, records);
    return *out ? SJ_OK : SJ_NOMEM;
}

void t98_keycache_close(T98KeyCache* cache) {
    if (!cache) return;
    DeleteCriticalSection(&cache->lock);
    sj_free(&cache->records);
    free(cache->path);
    free(cache->directory);
    free(cache);
}

/* ---- ntpath --------------------------------------------------------------------------------------- */
static wchar_t* full_path(const wchar_t* path) {
    DWORD n = GetFullPathNameW(path, 0, NULL, NULL), m;
    wchar_t* out;
    if (!n || !(out = (wchar_t*)malloc(n * sizeof(wchar_t)))) return NULL;
    m = GetFullPathNameW(path, n, out, NULL);
    if (!m || m >= n) {
        free(out);
        return NULL;
    }
    return out;
}

/* normcase of text[0..n) into a new string. */
static wchar_t* normcase(const wchar_t* text, size_t n) {
    wchar_t *slashes = (wchar_t*)malloc((n + 1) * sizeof(wchar_t)), *out;
    int size;
    size_t i;
    if (!slashes) return NULL;
    for (i = 0; i < n; ++i) slashes[i] = text[i] == L'/' ? L'\\' : text[i];
    slashes[n] = 0;
    if (!n) return slashes;
    size = LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, slashes, (int)n, NULL, 0, NULL, NULL, 0);
    if (size <= 0 || !(out = (wchar_t*)malloc(((size_t)size + 1) * sizeof(wchar_t)))) {
        free(slashes);
        return NULL;
    }
    LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, slashes, (int)n, out, size, NULL, NULL, 0);
    out[size] = 0;
    free(slashes);
    return out;
}

static int same_normcase(const wchar_t* a, size_t na, const wchar_t* b, size_t nb) {
    wchar_t *x = normcase(a, na), *y = normcase(b, nb);
    const int same = x && y && !wcscmp(x, y);
    free(x);
    free(y);
    return same;
}

/* ntpath.splitroot: the drive's length and where the tail starts. */
static void split_root(const wchar_t* p, size_t* drive, size_t* tail) {
    const size_t n = wcslen(p);
#define SEP(i) ((i) < n && (p[i] == L'\\' || p[i] == L'/'))
    if (SEP(0)) {
        if (SEP(1)) {
            size_t start = 2, index, index2;
            if (n >= 8 && SEP(0) && SEP(1) && p[2] == L'?' && SEP(3) && (p[4] | 32) == L'u' && (p[5] | 32) == L'n' &&
                (p[6] | 32) == L'c' && SEP(7))
                start = 8;
            for (index = start; index < n && !SEP(index); ++index) {}
            if (index >= n) { *drive = *tail = n; return; }
            for (index2 = index + 1; index2 < n && !SEP(index2); ++index2) {}
            if (index2 >= n) { *drive = *tail = n; return; }
            *drive = index2;
            *tail = index2 + 1;
        } else {
            *drive = 0;
            *tail = 1;
        }
    } else if (n >= 2 && p[1] == L':') {
        *drive = 2;
        *tail = SEP(2) ? 3 : 2;
    } else {
        *drive = *tail = 0;
    }
#undef SEP
}

typedef struct { const wchar_t* at; size_t length; } Part;

static size_t parts_of(const wchar_t* text, Part* parts, size_t capacity) {
    size_t count = 0;
    while (*text) {
        const wchar_t* end = text;
        while (*end && *end != L'\\') ++end;
        if (end > text && count < capacity) parts[count].at = text, parts[count].length = (size_t)(end - text), ++count;
        text = *end ? end + 1 : end;
    }
    return count;
}

static int to_utf8(const wchar_t* text, char** out, size_t* length) {
    const int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, -1, NULL, 0, NULL, NULL);
    if (n <= 0 || !(*out = (char*)malloc((size_t)n))) return 1;
    WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, -1, *out, n, NULL, NULL);
    *length = (size_t)n - 1;
    return 0;
}

int t98_keycache_identity(const T98KeyCache* cache, const wchar_t* recording, char** out, size_t* length) {
    enum { MAX_PARTS = 1024 };
    wchar_t *absolute = full_path(recording), *start = full_path(cache->directory), *joined = NULL, *identity = NULL;
    Part *from = NULL, *to = NULL;
    size_t start_drive, start_tail, path_drive, path_tail, nf, nt, i = 0, k, size = 0;
    int error = 1;
    if (!absolute || !start) goto done;
    split_root(start, &start_drive, &start_tail);
    split_root(absolute, &path_drive, &path_tail);
    if (!same_normcase(start, start_drive, absolute, path_drive)) {   /* another drive: the absolute path */
        identity = normcase(absolute, wcslen(absolute));
    } else {
        if (!(from = (Part*)malloc(MAX_PARTS * sizeof(Part))) || !(to = (Part*)malloc(MAX_PARTS * sizeof(Part)))) goto done;
        nf = parts_of(start + start_tail, from, MAX_PARTS);
        nt = parts_of(absolute + path_tail, to, MAX_PARTS);
        while (i < nf && i < nt && same_normcase(from[i].at, from[i].length, to[i].at, to[i].length)) ++i;
        for (k = 0; k < nf - i; ++k) size += 3;
        for (k = i; k < nt; ++k) size += to[k].length + 1;
        if (!(joined = (wchar_t*)malloc((size + 2) * sizeof(wchar_t)))) goto done;
        size = 0;
        for (k = 0; k < nf - i; ++k) {
            if (size) joined[size++] = L'\\';
            joined[size++] = L'.', joined[size++] = L'.';
        }
        for (k = i; k < nt; ++k) {
            if (size) joined[size++] = L'\\';
            memcpy(joined + size, to[k].at, to[k].length * sizeof(wchar_t));
            size += to[k].length;
        }
        if (!size) joined[size++] = L'.';
        joined[size] = 0;
        identity = normcase(joined, size);
    }
    if (identity) error = to_utf8(identity, out, length);
done:
    free(absolute);
    free(start);
    free(joined);
    free(identity);
    free(from);
    free(to);
    return error;
}

/* ---- lookup / remember --------------------------------------------------------------------------- */
static int file_stamp(const wchar_t* path, SjValue* out) {   /* [size, mtime_ns] */
    int64_t size, mtime;
    if (t98s_stamp(path, &size, &mtime)) return 1;
    *out = sj_array();
    if (sj_append(out, sj_int(size)) || sj_append(out, sj_int(mtime))) {
        sj_free(out);
        return 1;
    }
    return 0;
}

static int same_stamp(const wchar_t* path, const SjValue* stamp) {
    SjValue actual;
    int same;
    if (file_stamp(path, &actual)) return 0;
    same = sj_equal(&actual, stamp);
    sj_free(&actual);
    return same;
}

/* _context_current: no context, or its "edu" equals the companion file's current stamp (null when none). */
static int context_current(const SjValue* context, const wchar_t* metadata) {
    SjValue actual = sj_null(), none = sj_null();
    const SjValue* edu;
    int current;
    if (!context) return 1;
    if (context->kind != SJ_OBJECT) return 0;
    if (metadata && file_stamp(metadata, &actual)) actual = sj_null();
    edu = sj_get(context, "edu", 3);
    current = sj_equal(edu ? edu : &none, &actual);
    sj_free(&actual);
    return current;
}

static int key_of(const SjValue* value, int32_t* key) {
    int series, code;
    if (value->kind == SJ_STRING) return !t98_key_parse(value->text, value->length, 0, key);
    if (value->kind == SJ_INT && !value->big) {
        if (t98_key_split(value->integer, &series, &code)) return 0;
        *key = (int32_t)value->integer;
        return 1;
    }
    return 0;
}

int32_t t98_keycache_lookup(T98KeyCache* cache, const wchar_t* recording, const SjValue* frequency,
                            const SjValue* user_code, const SjValue* stamp, const SjValue* context,
                            const wchar_t* metadata) {
    const SjValue none = sj_null();
    const SjValue *row, *field;
    char* identity;
    size_t length;
    int32_t key = 0;
    if (!same_stamp(recording, stamp) || !context_current(context, metadata)) return 0;
    if (t98_keycache_identity(cache, recording, &identity, &length)) return 0;
    EnterCriticalSection(&cache->lock);
    row = sj_get(&cache->records, identity, length);
    if (row && row->kind == SJ_OBJECT) {
        int match = (field = sj_get(row, "stamp", 5)) && sj_equal(field, stamp);
        match = match && sj_equal((field = sj_get(row, "frequency", 9)) ? field : &none, frequency);
        match = match && sj_equal((field = sj_get(row, "uc", 2)) ? field : &none, user_code);
        if (match && context) match = (field = sj_get(row, "context", 7)) && sj_equal(field, context);
        if (match && (field = sj_get(row, "key", 3)) && !key_of(field, &key)) key = 0;
    }
    LeaveCriticalSection(&cache->lock);
    free(identity);
    return key;
}

static int make_directories(const wchar_t* path) {   /* Path(path).parent.mkdir(parents=True, exist_ok=True) */
    wchar_t* folder = copy_wide(path);
    wchar_t* cut;
    size_t i, drive, tail;
    DWORD attributes;
    int ok = 0;
    if (!folder) return 0;
    for (cut = folder + wcslen(folder); cut > folder && cut[-1] != L'\\' && cut[-1] != L'/'; --cut) {}
    if (cut == folder) { free(folder); return 1; }   /* the current folder */
    *cut = 0;
    split_root(folder, &drive, &tail);
    for (i = tail; folder[i]; ++i)
        if (folder[i] == L'\\' || folder[i] == L'/') {
            const wchar_t keep = folder[i];
            folder[i] = 0;
            if (folder[0]) CreateDirectoryW(folder, NULL);
            folder[i] = keep;
        }
    if (folder[0]) CreateDirectoryW(folder, NULL);
    attributes = GetFileAttributesW(folder);
    ok = !folder[0] || (attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_DIRECTORY));
    free(folder);
    return ok;
}

/* A new uniquely named temporary file next to the cache (NamedTemporaryFile(prefix=name + ".", suffix=".tmp")). */
static wchar_t* write_temporary(const wchar_t* path, const SjBuffer* text) {
    static const wchar_t letters[] = L"abcdefghijklmnopqrstuvwxyz0123456789_";
    const size_t n = wcslen(path);
    wchar_t* name = (wchar_t*)malloc((n + 16) * sizeof(wchar_t));
    int attempt, i;
    if (!name) return NULL;
    for (attempt = 0; attempt < 100; ++attempt) {
        HANDLE file;
        DWORD written = 0;
        BOOL ok;
        memcpy(name, path, n * sizeof(wchar_t));
        name[n] = L'.';
        for (i = 0; i < 8; ++i) {
            unsigned value = 0;
            rand_s(&value);
            name[n + 1 + i] = letters[value % 37];
        }
        wcscpy_s(name + n + 9, 7, L".tmp");
        file = CreateFileW(name, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                           CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
        if (file == INVALID_HANDLE_VALUE) {
            if (GetLastError() == ERROR_FILE_EXISTS) continue;
            break;
        }
        ok = WriteFile(file, text->data, (DWORD)text->length, &written, NULL) && written == text->length;
        ok = CloseHandle(file) && ok;
        if (ok) return name;
        DeleteFileW(name);
        break;
    }
    free(name);
    return NULL;
}

int t98_keycache_remember(T98KeyCache* cache, const wchar_t* recording, int64_t frequency, const SjValue* user_code,
                          int32_t key, const SjValue* stamp, const SjValue* context, const wchar_t* metadata) {
    char key_text[16], *identity = NULL;
    size_t length;
    SjValue row = sj_object(), item, updated = sj_null(), document = sj_object();
    SjBuffer text = {0, 0, 0};
    wchar_t* staged = NULL;
    int saved = 0;
    if (!same_stamp(recording, stamp) || !context_current(context, metadata) || !t98_key_format(key, key_text))
        return 0;
    if (t98_keycache_identity(cache, recording, &identity, &length)) return 0;
    /* dict(stamp=list(stamp), frequency=..., uc=..., key=..., context=...) in this order */
    if (sj_copy(stamp, &item) || sj_push(&row, "stamp", 5, item) || sj_push(&row, "frequency", 9, sj_int(frequency)) || sj_copy(user_code, &item) || sj_push(&row, "uc", 2, item) ||
        sj_string(&item, key_text, strlen(key_text)) || sj_push(&row, "key", 3, item) ||
        (context && (sj_copy(context, &item) || sj_push(&row, "context", 7, item)))) {
        sj_free(&row);
        free(identity);
        return 0;
    }
    EnterCriticalSection(&cache->lock);
    if (!sj_copy(&cache->records, &updated)) {
        /* sj_set / sj_push take the value whether they succeed or not */
        int error = sj_set(&updated, identity, length, row);
        row = sj_null();
        /* dict(version=2, records=updated), written as json.dump(..., ensure_ascii=False) */
        error = error || sj_push(&document, "version", 7, sj_int(2));
        if (!error) {
            error = sj_push(&document, "records", 7, updated);
            updated = sj_null();
        }
        if (!error) {
            if (make_directories(cache->path) && !sj_write(&document, -1, 0, 0, &text) &&
                (staged = write_temporary(cache->path, &text))) {
                if (same_stamp(recording, stamp) && context_current(context, metadata) &&
                    MoveFileExW(staged, cache->path, MOVEFILE_REPLACE_EXISTING)) {
                    SjValue* records = sj_get(&document, "records", 7);
                    sj_free(&cache->records);
                    cache->records = *records;
                    *records = sj_null();
                    saved = 1;
                } else {
                    DeleteFileW(staged);
                }
            }
        }
    }
    LeaveCriticalSection(&cache->lock);
    sj_free(&row);
    sj_free(&updated);
    sj_free(&document);
    sj_buffer_free(&text);
    free(staged);
    free(identity);
    return saved;
}
