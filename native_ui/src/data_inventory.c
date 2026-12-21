/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define _CRT_SECURE_NO_WARNINGS
#include "data_inventory.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

typedef struct { DiRecord *items; int count, cap; } Records;

static void add(Records *r, const DiRecord *record) {
    if (r->count == r->cap) {
        r->cap = r->cap ? r->cap * 2 : 128;
        r->items = (DiRecord *)realloc(r->items, (size_t)r->cap * sizeof(DiRecord));
    }
    r->items[r->count++] = *record;
}

static void to_wide(const char *utf8, wchar_t *out, int size) { MultiByteToWideChar(CP_UTF8, 0, utf8, -1, out, size); }
static void to_utf8(const wchar_t *wide, char *out, int size) { WideCharToMultiByte(CP_UTF8, 0, wide, -1, out, size, NULL, NULL); }

/* the time of a find-data entry as CPython's os.stat computes st_mtime: sec + nsec * 1e-9 */
static double mtime_of(const FILETIME *ft) {
    const int64_t ticks = (((int64_t)ft->dwHighDateTime << 32) | ft->dwLowDateTime) - 116444736000000000LL;
    const int64_t sec = ticks >= 0 ? ticks / 10000000 : -((-ticks + 9999999) / 10000000);
    const int64_t nsec = (ticks - sec * 10000000) * 100;
    return (double)sec + (double)nsec * 1e-9;
}

static int is_symlink(const WIN32_FIND_DATAW *d) { return (d->dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && d->dwReserved0 == 0xA000000CUL; }
static int is_dir_nofollow(const WIN32_FIND_DATAW *d) { return (d->dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) && !is_symlink(d); }
static int is_file_entry(const WIN32_FIND_DATAW *d) { return !(d->dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) && !is_symlink(d); }
static int dots(const wchar_t *name) { return !wcscmp(name, L".") || !wcscmp(name, L".."); }

static HANDLE find_first(const wchar_t *dir, WIN32_FIND_DATAW *data) {
    wchar_t pattern[1100];
    swprintf(pattern, 1100, L"%ls\\*", dir);
    return FindFirstFileExW(pattern, FindExInfoBasic, data, FindExSearchNameMatch, NULL, FIND_FIRST_EX_LARGE_FETCH);
}

static int ends_with_lower(const wchar_t *name, const wchar_t *ext) {
    const size_t n = wcslen(name), e = wcslen(ext);
    size_t i;
    if (n < e) return 0;
    for (i = 0; i < e; ++i)
        if (towlower(name[n - e + i]) != ext[i]) return 0;
    return 1;
}

/* _walk(path) summed: every file below path (directories that are not symlinks are entered) */
typedef struct { int64_t bytes, files, counted; double newest; } Sum;

static void walk(const wchar_t *root, const wchar_t *count_ext, Sum *sum) {
    wchar_t **pending = (wchar_t **)malloc(sizeof(wchar_t *) * 64);
    int n = 1, cap = 64;
    pending[0] = _wcsdup(root);
    while (n) {
        wchar_t *dir = pending[--n];
        WIN32_FIND_DATAW d;
        HANDLE h = find_first(dir, &d);
        if (h != INVALID_HANDLE_VALUE) {
            do {
                if (dots(d.cFileName)) continue;
                if (is_dir_nofollow(&d)) {
                    wchar_t path[1100];
                    swprintf(path, 1100, L"%ls\\%ls", dir, d.cFileName);
                    if (n == cap) { cap *= 2; pending = (wchar_t **)realloc(pending, sizeof(wchar_t *) * (size_t)cap); }
                    pending[n++] = _wcsdup(path);
                } else {
                    const double m = mtime_of(&d.ftLastWriteTime);
                    sum->bytes += ((int64_t)d.nFileSizeHigh << 32) | d.nFileSizeLow;
                    ++sum->files;
                    if (!count_ext || ends_with_lower(d.cFileName, count_ext)) ++sum->counted;
                    if (sum->files == 1 || m > sum->newest) sum->newest = m;
                }
            } while (FindNextFileW(h, &d));
            FindClose(h);
        }
        free(dir);
    }
    free(pending);
}

static int name_day(const wchar_t *name, char *day) {   /* "yyyyMMdd_..." -> "yyyy-MM-dd" */
    int i;
    if (wcslen(name) < 8) return 0;
    for (i = 0; i < 8; ++i)
        if (name[i] < L'0' || name[i] > L'9') return 0;
    snprintf(day, 12, "%c%c%c%c-%c%c-%c%c", (char)name[0], (char)name[1], (char)name[2], (char)name[3], (char)name[4], (char)name[5],
             (char)name[6], (char)name[7]);
    return 1;
}

static int is_day_folder(const wchar_t *name) {
    int i;
    if (wcslen(name) != 10) return 0;
    for (i = 0; i < 10; ++i) {
        if (i == 4 || i == 7) { if (name[i] != L'-') return 0; }
        else if (name[i] < L'0' || name[i] > L'9') return 0;
    }
    return 1;
}

static void fill(DiRecord *r, int root, const char *day, const wchar_t *dir, const wchar_t *name) {
    wchar_t path[1100];
    memset(r, 0, sizeof *r);
    r->root = root;
    snprintf(r->day, sizeof r->day, "%s", day);
    swprintf(path, 1100, L"%ls\\%ls", dir, name);
    to_utf8(path, r->path, sizeof r->path);
}

/* raw / edu / rec: day folders (summed) and loose files named yyyyMMdd_... with the extension */
static void scan_day_root(Records *out, int root, const wchar_t *dir, const wchar_t *ext) {
    WIN32_FIND_DATAW d;
    HANDLE h = find_first(dir, &d);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        DiRecord r;
        char day[12];
        if (dots(d.cFileName)) continue;
        if (is_dir_nofollow(&d) && is_day_folder(d.cFileName)) {
            wchar_t sub[1100];
            Sum sum = {0};
            swprintf(sub, 1100, L"%ls\\%ls", dir, d.cFileName);
            walk(sub, ext, &sum);
            to_utf8(d.cFileName, day, sizeof day);
            fill(&r, root, day, dir, d.cFileName);
            r.is_folder = 1;
            r.bytes = sum.bytes; r.count = sum.counted; r.newest = sum.files ? sum.newest : 0.0; r.file_count = sum.files;
            add(out, &r);
        } else if (is_file_entry(&d) && ends_with_lower(d.cFileName, ext) && name_day(d.cFileName, day)) {
            fill(&r, root, day, dir, d.cFileName);
            r.bytes = ((int64_t)d.nFileSizeHigh << 32) | d.nFileSizeLow;
            r.count = 1;
            r.newest = mtime_of(&d.ftLastWriteTime);
            add(out, &r);
        }
    } while (FindNextFileW(h, &d));
    FindClose(h);
}

DiRecord *di_scan(const char *raw, const char *edu, const char *rec, const char *dqpsk, const char *monitor, const char *iq_capture,
                  const char *gain_compare, int *count) {
    Records out = {0};
    wchar_t dir[1100];
    WIN32_FIND_DATAW d;
    HANDLE h;
    int k;
    to_wide(raw, dir, 1100); scan_day_root(&out, DI_RAW, dir, L".t98raw");
    to_wide(edu, dir, 1100); scan_day_root(&out, DI_EDU, dir, L".jsonl");
    to_wide(rec, dir, 1100); scan_day_root(&out, DI_REC, dir, L".wav");
    to_wide(dqpsk, dir, 1100);   /* DQPSK sessions: every directory named yyyyMMdd_... */
    if ((h = find_first(dir, &d)) != INVALID_HANDLE_VALUE) {
        do {
            DiRecord r;
            char day[12];
            if (dots(d.cFileName) || !is_dir_nofollow(&d) || !name_day(d.cFileName, day)) continue;
            {
                wchar_t sub[1100];
                Sum sum = {0};
                swprintf(sub, 1100, L"%ls\\%ls", dir, d.cFileName);
                walk(sub, NULL, &sum);
                fill(&r, DI_DQPSK, day, dir, d.cFileName);
                r.is_folder = 1;
                r.bytes = sum.bytes; r.count = sum.counted; r.newest = sum.files ? sum.newest : 0.0; r.file_count = sum.files;
                add(&out, &r);
            }
        } while (FindNextFileW(h, &d));
        FindClose(h);
    }
    to_wide(monitor, dir, 1100);   /* usage_<day>.csv and sync_<day>.jsonl */
    if ((h = find_first(dir, &d)) != INVALID_HANDLE_VALUE) {
        do {
            DiRecord r;
            char name[300], day[12];
            const char *prefix = NULL;
            size_t length;
            if (dots(d.cFileName) || !is_file_entry(&d)) continue;
            to_utf8(d.cFileName, name, sizeof name);
            length = strlen(name);
            if (length == 20 && !strncmp(name, "usage_", 6) && !strcmp(name + 16, ".csv")) prefix = "usage_";
            else if (length == 21 && !strncmp(name, "sync_", 5) && !strcmp(name + 15, ".jsonl")) prefix = "sync_";
            if (!prefix) continue;
            {
                const char *date = name + strlen(prefix);
                int ok = 1, i;
                for (i = 0; i < 10 && ok; ++i) ok = (i == 4 || i == 7) ? date[i] == '-' : isdigit((unsigned char)date[i]) != 0;
                if (!ok) continue;
                snprintf(day, sizeof day, "%.10s", date);
            }
            fill(&r, DI_MONITOR, day, dir, d.cFileName);
            r.bytes = ((int64_t)d.nFileSizeHigh << 32) | d.nFileSizeLow;
            r.count = 1;
            r.newest = mtime_of(&d.ftLastWriteTime);
            add(&out, &r);
        } while (FindNextFileW(h, &d));
        FindClose(h);
    }
    for (k = 0; k < 2; ++k) {   /* iq_capture, gain_compare: the day comes from the name (gain_compare_ first stripped) */
        to_wide(k == 0 ? iq_capture : gain_compare, dir, 1100);
        if ((h = find_first(dir, &d)) == INVALID_HANDLE_VALUE) continue;
        do {
            DiRecord r;
            char day[12];
            const wchar_t *base = d.cFileName;
            if (dots(d.cFileName) || !is_file_entry(&d)) continue;
            if (!wcsncmp(base, L"gain_compare_", 13)) base += 13;
            if (!name_day(base, day)) continue;
            fill(&r, DI_IQ, day, dir, d.cFileName);
            r.bytes = ((int64_t)d.nFileSizeHigh << 32) | d.nFileSizeLow;
            {   /* name.endswith(".json"): case-sensitive */
                const size_t n = wcslen(d.cFileName);
                r.count = (n >= 5 && !wcscmp(d.cFileName + n - 5, L".json")) ? 0 : 1;
            }
            r.newest = mtime_of(&d.ftLastWriteTime);
            add(&out, &r);
        } while (FindNextFileW(h, &d));
        FindClose(h);
    }
    *count = out.count;
    return out.items ? out.items : (DiRecord *)calloc(1, sizeof(DiRecord));
}

void di_free(DiRecord *records) { free(records); }
