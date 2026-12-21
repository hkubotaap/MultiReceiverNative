/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* RecordingIndex's EDU location map held in C (app/recording_index.py scan_edu / edu_file).
 *
 * The map was {day folder: {base: (path, size, mtime_ns)}} as Python objects, and every day folder's listing was
 * kept by recording_scan.DirScanCache as tuples too: about 65 MB for 111,000 recordings. Here each day folder keeps
 * its .jsonl entries as UTF-8 base names, sizes and times with a hash index; the path is made when one is asked for
 * (join_name(folder, base + ".jsonl"), the string the map held).
 *
 * A folder is listed here with the rules of scan_codec_py.c's scan_directory and filtered as
 * t98py_edu_day_part filters: a name whose first 8 characters are not ASCII (str.isdigit could judge Unicode
 * digits), a name with a lone surrogate, a reparse point or a device hands the folder back to the Python code
 * (NotImplemented). Every function runs under the GIL except the directory listing itself, which fills a
 * folder table that replaces the old one only once it is complete. */
#include "settings_store_py.h"
#include <stdlib.h>
#include <string.h>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

#define CAPSULE "t98.edu_store"
#define EPOCH_TICKS 116444736000000000LL
#define EXT L".jsonl"
#define EXT_LENGTH 6

typedef struct {
    uint32_t offset, length;   /* the base name in the folder's text */
    long long size, mtime_ns;
} Entry;

typedef struct {
    char day[32];              /* UTF-8 of the day folder name as the caller gave it */
    PyObject* path;            /* the folder (str) */
    PyObject* separator;       /* os.sep */
    Entry* entries;
    size_t count, capacity;
    char* text;                /* base names, back to back */
    size_t text_length, text_capacity;
    uint32_t* slots;           /* hash index: entry + 1, 0 = empty */
    size_t slot_count;         /* a power of two */
    unsigned long long version;
} Folder;

typedef struct {
    Folder** folders;
    size_t count, capacity;
    unsigned long long versions;
} Store;

static uint32_t hash_of(const char* text, size_t length) {
    uint32_t h = 2166136261u;
    size_t i;
    for (i = 0; i < length; ++i) h = (h ^ (unsigned char)text[i]) * 16777619u;
    return h;
}

static void folder_free(Folder* f) {
    if (!f) return;
    Py_XDECREF(f->path);
    Py_XDECREF(f->separator);
    free(f->entries);
    free(f->text);
    free(f->slots);
    free(f);
}

static void store_free(Store* s) {
    size_t i;
    if (!s) return;
    for (i = 0; i < s->count; ++i) folder_free(s->folders[i]);
    free(s->folders);
    free(s);
}

static void destroy(PyObject* capsule) { store_free((Store*)PyCapsule_GetPointer(capsule, CAPSULE)); }

static Store* store_of(PyObject* capsule) { return (Store*)PyCapsule_GetPointer(capsule, CAPSULE); }

static Py_ssize_t find_folder(const Store* s, const char* day) {
    size_t i;
    for (i = 0; i < s->count; ++i)
        if (!strcmp(s->folders[i]->day, day)) return (Py_ssize_t)i;
    return -1;
}

/* 0 on success, -1 out of memory */
static int add_entry(Folder* f, const char* base, size_t length, long long size, long long mtime_ns) {
    Entry* e;
    if (f->count == f->capacity) {
        size_t capacity = f->capacity ? 2 * f->capacity : 256;
        Entry* grown = (Entry*)realloc(f->entries, capacity * sizeof(Entry));
        if (!grown) return -1;
        f->entries = grown;
        f->capacity = capacity;
    }
    if (f->text_length + length > f->text_capacity) {
        size_t capacity = f->text_capacity ? 2 * f->text_capacity : 8192;
        char* grown;
        while (capacity < f->text_length + length) capacity *= 2;
        if (!(grown = (char*)realloc(f->text, capacity))) return -1;
        f->text = grown;
        f->text_capacity = capacity;
    }
    memcpy(f->text + f->text_length, base, length);
    e = &f->entries[f->count++];
    e->offset = (uint32_t)f->text_length;
    e->length = (uint32_t)length;
    e->size = size;
    e->mtime_ns = mtime_ns;
    f->text_length += length;
    return 0;
}

static const Entry* lookup(const Folder* f, const char* base, size_t length) {
    size_t mask, at;
    if (!f->slot_count) return NULL;
    mask = f->slot_count - 1;
    at = hash_of(base, length) & mask;
    for (;;) {
        const uint32_t slot = f->slots[at];
        const Entry* e;
        if (!slot) return NULL;
        e = &f->entries[slot - 1];
        if (e->length == length && !memcmp(f->text + e->offset, base, length)) return e;
        at = (at + 1) & mask;
    }
}

/* The hash index; a later entry with the same base replaces the earlier one, as a dict assignment does. */
static int index_entries(Folder* f) {
    size_t slots = 16, i;
    while (slots < 2 * f->count) slots *= 2;
    if (!(f->slots = (uint32_t*)calloc(slots, sizeof(uint32_t)))) return -1;
    f->slot_count = slots;
    for (i = 0; i < f->count; ++i) {
        const Entry* e = &f->entries[i];
        size_t at = hash_of(f->text + e->offset, e->length) & (slots - 1);
        for (;;) {
            const uint32_t slot = f->slots[at];
            if (!slot) {
                f->slots[at] = (uint32_t)(i + 1);
                break;
            }
            {
                Entry* other = &f->entries[slot - 1];
                if (other->length == e->length && !memcmp(f->text + other->offset, f->text + e->offset, e->length)) {
                    other->size = e->size;          /* same base: the later listing row wins */
                    other->mtime_ns = e->mtime_ns;
                    break;
                }
            }
            at = (at + 1) & (slots - 1);
        }
    }
    return 0;
}

/* The day "yyyy-MM-dd" of a base whose first 8 bytes are ASCII digits; 0 none, 1 day, -1 not ASCII. */
static int day_of(const char* name, size_t length, char out[11]) {
    size_t i;
    for (i = 0; i < 8 && i < length; ++i)
        if ((unsigned char)name[i] >= 0x80) return -1;
    if (length < 8) return 0;
    for (i = 0; i < 8; ++i)
        if (name[i] < '0' || name[i] > '9') return 0;
    memcpy(out, name, 4);
    out[4] = '-';
    memcpy(out + 5, name + 4, 2);
    out[7] = '-';
    memcpy(out + 8, name + 6, 2);
    out[10] = 0;
    return 1;
}

/* edu_store_new() -> store */
PyObject* t98py_edu_store_new(PyObject* self, PyObject* unused) {
    Store* s = (Store*)calloc(1, sizeof(Store));
    PyObject* capsule;
    (void)self;
    (void)unused;
    if (!s) return PyErr_NoMemory();
    if (!(capsule = PyCapsule_New(s, CAPSULE, destroy))) store_free(s);
    return capsule;
}

/* Listing of one folder (no GIL): its matching .jsonl entries into f. Returns 0, 1 fall back to Python,
 * -1 out of memory; *error the Windows error (0 none) and *subdirs whether it has subfolders. */
static int list_folder(const wchar_t* wide, const char* day, Folder* f, DWORD* error, int* subdirs) {
    size_t n = wcslen(wide);
    wchar_t* pattern = (wchar_t*)malloc((n + 3) * sizeof(wchar_t));
    WIN32_FIND_DATAW item;
    HANDLE find;
    char name[4 * MAX_PATH + 8];
    int result = 0;
    *error = 0;
    *subdirs = 0;
    if (!pattern) return -1;
    memcpy(pattern, wide, n * sizeof(wchar_t));
    if (wide[n - 1] != L'\\' && wide[n - 1] != L'/') pattern[n++] = L'\\';
    pattern[n++] = L'*';
    pattern[n] = 0;
    find = FindFirstFileExW(pattern, FindExInfoBasic, &item, FindExSearchNameMatch, NULL, FIND_FIRST_EX_LARGE_FETCH);
    free(pattern);
    if (find == INVALID_HANDLE_VALUE) {
        DWORD failure = GetLastError();
        if (failure == ERROR_FILE_NOT_FOUND) {
            const DWORD attributes = GetFileAttributesW(wide);
            if (attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_DIRECTORY)) failure = 0;
        }
        *error = failure;
        return 0;
    }
    do {
        const size_t length = wcslen(item.cFileName);
        int bytes, kind;
        char found[11];
        long long size, ticks;
        if (!wcscmp(item.cFileName, L".") || !wcscmp(item.cFileName, L"..")) continue;
        if (item.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) {
            result = 1;
            break;
        }
        if (item.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            *subdirs = 1;
            continue;
        }
        if (length < EXT_LENGTH || wmemcmp(item.cFileName + length - EXT_LENGTH, EXT, EXT_LENGTH)) continue;
        bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, item.cFileName, (int)length, name,
                                    (int)sizeof(name), NULL, NULL);
        if (bytes <= 0) {          /* a lone surrogate (or a name too long): the Python code decides */
            result = 1;
            break;
        }
        if ((kind = day_of(name, (size_t)bytes - EXT_LENGTH, found)) < 0) {
            result = 1;
            break;
        }
        if (!kind || strcmp(found, day)) continue;
        size = ((long long)item.nFileSizeHigh << 32) | item.nFileSizeLow;
        ticks = ((long long)item.ftLastWriteTime.dwHighDateTime << 32) | item.ftLastWriteTime.dwLowDateTime;
        if (add_entry(f, name, (size_t)bytes - EXT_LENGTH, size, (ticks - EPOCH_TICKS) * 100) < 0) {
            result = -1;
            break;
        }
    } while (FindNextFileW(find, &item));
    if (!result) {
        const DWORD failure = GetLastError();
        *error = failure == ERROR_NO_MORE_FILES ? 0 : failure;
    }
    FindClose(find);
    return result;
}

/* edu_store_scan(store, day, folder, separator) -> (entries, has subfolders, error) or NotImplemented.
 * Lists folder and makes its table the day's (replacing the old one), entries listed before an error included. */
PyObject* t98py_edu_store_scan(PyObject* self, PyObject* args) {
    PyObject *capsule, *day_object, *path, *separator;
    Store* s;
    Folder* f;
    const char* day;
    wchar_t* wide;
    DWORD error;
    int subdirs, listed;
    Py_ssize_t at;
    (void)self;
    if (!PyArg_ParseTuple(args, "OUUU", &capsule, &day_object, &path, &separator) || !(s = store_of(capsule)))
        return NULL;
    if (!(day = PyUnicode_AsUTF8AndSize(day_object, NULL))) {
        PyErr_Clear();
        return t98py_not_implemented();
    }
    if (strlen(day) >= sizeof(f->day) || PyUnicode_GetLength(path) == 0) return t98py_not_implemented();
    if (!(wide = t98py_wide_path(path))) return NULL;
    if (!(f = (Folder*)calloc(1, sizeof(Folder)))) {
        PyMem_Free(wide);
        return PyErr_NoMemory();
    }
    strcpy(f->day, day);
    Py_BEGIN_ALLOW_THREADS
    listed = list_folder(wide, day, f, &error, &subdirs);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    if (listed == 1) {
        folder_free(f);
        return t98py_not_implemented();
    }
    if (listed < 0 || index_entries(f) < 0) {
        folder_free(f);
        return PyErr_NoMemory();
    }
    Py_INCREF(path);
    Py_INCREF(separator);
    f->path = path;
    f->separator = separator;
    f->version = ++s->versions;
    at = find_folder(s, day);
    if (at >= 0) {
        folder_free(s->folders[at]);
        s->folders[at] = f;
    } else {
        if (s->count == s->capacity) {
            size_t capacity = s->capacity ? 2 * s->capacity : 64;
            Folder** grown = (Folder**)realloc(s->folders, capacity * sizeof(Folder*));
            if (!grown) {
                folder_free(f);
                return PyErr_NoMemory();
            }
            s->folders = grown;
            s->capacity = capacity;
        }
        s->folders[s->count++] = f;
    }
    return Py_BuildValue("(nik)", (Py_ssize_t)f->count, subdirs, (unsigned long)error);
}

/* recording_scan.join_name(folder, base + ".jsonl") */
static PyObject* path_of(const Folder* f, const Entry* e) {
    const Py_ssize_t n = PyUnicode_GetLength(f->path);
    const Py_UCS4 last = n > 0 ? PyUnicode_ReadChar(f->path, n - 1) : 0;
    PyObject *name, *head, *out;
    char buffer[512];
    char* text = e->length + EXT_LENGTH < sizeof(buffer) ? buffer : (char*)malloc(e->length + EXT_LENGTH + 1);
    if (!text) return PyErr_NoMemory();
    memcpy(text, f->text + e->offset, e->length);
    memcpy(text + e->length, ".jsonl", EXT_LENGTH);
    name = PyUnicode_DecodeUTF8(text, (Py_ssize_t)(e->length + EXT_LENGTH), "strict");
    if (text != buffer) free(text);
    if (!name) return NULL;
    if (n > 0 && (last == '\\' || last == '/')) {
        out = PyUnicode_Concat(f->path, name);
    } else {
        head = PyUnicode_Concat(f->path, f->separator);
        out = head ? PyUnicode_Concat(head, name) : NULL;
        Py_XDECREF(head);
    }
    Py_DECREF(name);
    return out;
}

static PyObject* row_of(const Folder* f, const Entry* e) {
    PyObject *path = path_of(f, e), *row;
    if (!path) return NULL;
    row = Py_BuildValue("(OLL)", path, e->size, e->mtime_ns);
    Py_DECREF(path);
    return row;
}

static const Folder* folder_arg(PyObject* args, PyObject** extra, int with_extra) {
    PyObject *capsule, *day_object;
    Store* s;
    const char* day;
    Py_ssize_t at;
    if (with_extra) {
        if (!PyArg_ParseTuple(args, "OUO", &capsule, &day_object, extra)) return NULL;
    } else if (!PyArg_ParseTuple(args, "OU", &capsule, &day_object)) {
        return NULL;
    }
    if (!(s = store_of(capsule))) return NULL;
    if (!(day = PyUnicode_AsUTF8AndSize(day_object, NULL))) return NULL;
    at = find_folder(s, day);
    if (at < 0) {
        PyErr_SetString(PyExc_KeyError, day);
        return NULL;
    }
    return s->folders[at];
}

/* edu_store_get(store, day, base) -> (path, size, mtime_ns), None (not in the day's table) or False (no table) */
PyObject* t98py_edu_store_get(PyObject* self, PyObject* args) {
    PyObject *capsule, *day_object, *base;
    Store* s;
    const char *day, *text;
    Py_ssize_t at, length;
    const Entry* e;
    (void)self;
    if (!PyArg_ParseTuple(args, "OUO", &capsule, &day_object, &base) || !(s = store_of(capsule))) return NULL;
    if (!(day = PyUnicode_AsUTF8AndSize(day_object, NULL))) {
        PyErr_Clear();
        Py_RETURN_FALSE;
    }
    at = find_folder(s, day);
    if (at < 0) Py_RETURN_FALSE;
    if (!PyUnicode_Check(base) || !(text = PyUnicode_AsUTF8AndSize(base, &length))) {
        PyErr_Clear();     /* a non-str or lone-surrogate key is in no listing that reached C */
        Py_RETURN_NONE;
    }
    e = lookup(s->folders[at], text, (size_t)length);
    if (!e) Py_RETURN_NONE;
    return row_of(s->folders[at], e);
}

/* edu_store_items(store, day) -> {base: (path, size, mtime_ns)} in listing order (KeyError without a table) */
PyObject* t98py_edu_store_items(PyObject* self, PyObject* args) {
    const Folder* f = folder_arg(args, NULL, 0);
    PyObject* out;
    size_t i;
    (void)self;
    if (!f || !(out = PyDict_New())) return NULL;
    for (i = 0; i < f->count; ++i) {
        const Entry* e = &f->entries[i];
        PyObject *key, *row;
        if (lookup(f, f->text + e->offset, e->length) != e) continue;   /* a base listed twice: kept once */
        key = PyUnicode_DecodeUTF8(f->text + e->offset, (Py_ssize_t)e->length, "strict");
        row = key ? row_of(f, e) : NULL;
        if (!row || PyDict_SetItem(out, key, row) < 0) {
            Py_XDECREF(key);
            Py_XDECREF(row);
            Py_DECREF(out);
            return NULL;
        }
        Py_DECREF(key);
        Py_DECREF(row);
    }
    return out;
}

/* edu_store_version(store, day) -> int (changes whenever the day's table is replaced) or None */
PyObject* t98py_edu_store_version(PyObject* self, PyObject* args) {
    PyObject *capsule, *day_object;
    Store* s;
    const char* day;
    Py_ssize_t at;
    (void)self;
    if (!PyArg_ParseTuple(args, "OU", &capsule, &day_object) || !(s = store_of(capsule))) return NULL;
    if (!(day = PyUnicode_AsUTF8AndSize(day_object, NULL))) {
        PyErr_Clear();
        Py_RETURN_NONE;
    }
    at = find_folder(s, day);
    if (at < 0) Py_RETURN_NONE;
    return PyLong_FromUnsignedLongLong(s->folders[at]->version);
}

/* edu_store_days(store) -> [day, ...] */
PyObject* t98py_edu_store_days(PyObject* self, PyObject* capsule) {
    Store* s = store_of(capsule);
    PyObject* out;
    size_t i;
    (void)self;
    if (!s || !(out = PyList_New((Py_ssize_t)s->count))) return NULL;
    for (i = 0; i < s->count; ++i) {
        PyObject* day = PyUnicode_FromString(s->folders[i]->day);
        if (!day) {
            Py_DECREF(out);
            return NULL;
        }
        PyList_SetItem(out, (Py_ssize_t)i, day);
    }
    return out;
}

/* edu_store_drop(store, days) -> number dropped: the tables of those days go */
PyObject* t98py_edu_store_drop(PyObject* self, PyObject* args) {
    PyObject *capsule, *days, *iterator, *day_object;
    Store* s;
    Py_ssize_t dropped = 0;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO", &capsule, &days) || !(s = store_of(capsule))) return NULL;
    if (!(iterator = PyObject_GetIter(days))) return NULL;
    while ((day_object = PyIter_Next(iterator))) {
        const char* day = PyUnicode_Check(day_object) ? PyUnicode_AsUTF8AndSize(day_object, NULL) : NULL;
        Py_ssize_t at;
        if (!day) PyErr_Clear();
        else if ((at = find_folder(s, day)) >= 0) {
            folder_free(s->folders[at]);
            s->folders[at] = s->folders[--s->count];
            ++dropped;
        }
        Py_DECREF(day_object);
    }
    Py_DECREF(iterator);
    if (PyErr_Occurred()) return NULL;
    return PyLong_FromSsize_t(dropped);
}

/* edu_store_memory(store) -> bytes held */
PyObject* t98py_edu_store_memory(PyObject* self, PyObject* capsule) {
    Store* s = store_of(capsule);
    size_t total, i;
    (void)self;
    if (!s) return NULL;
    total = sizeof(Store) + s->capacity * sizeof(Folder*);
    for (i = 0; i < s->count; ++i) {
        const Folder* f = s->folders[i];
        total += sizeof(Folder) + f->capacity * sizeof(Entry) + f->text_capacity + f->slot_count * sizeof(uint32_t);
    }
    return PyLong_FromSize_t(total);
}
