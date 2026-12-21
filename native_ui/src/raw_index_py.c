/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* RecordingIndex's RAW inventory held in C (app/recording_index.py set_raw_files / pool_candidates).
 *
 * The inventory was {base: path} for every RAW file (recording_index._base_of): 112,000 new base strings and a
 * dict, about 14 MB. Here the paths stay the caller's list of str (shared with key_tool's listing) and the bases
 * are UTF-8 bytes with a hash index into that list, with the dict's rules: a base seen again keeps its first
 * position and takes the later path. maps_pool (index_maps_py.c) asks it directly (t98ix_raw_index_has).
 * A path that is not a str or holds a lone surrogate hands the inventory back to Python (NotImplemented).
 * Every function runs under the GIL. */
#include "index_codec.h"
#include <stdlib.h>
#include <string.h>

#define CAPSULE "t98.raw_index"

typedef struct {
    uint32_t offset, length;   /* the base in text */
    uint32_t hash;
    uint32_t path;             /* index of its (latest) path in paths */
} Base;

typedef struct {
    PyObject* paths;           /* list of str: every path given, in order */
    Base* bases;               /* unique bases in first-seen order */
    size_t count;
    char* text;
    size_t text_length;
    uint32_t* slots;           /* base + 1, 0 = empty; a power of two */
    size_t slot_count;
} RawIndex;

static uint32_t hash_of(const char* text, size_t length) {
    uint32_t h = 2166136261u;
    size_t i;
    for (i = 0; i < length; ++i) h = (h ^ (unsigned char)text[i]) * 16777619u;
    return h;
}

static void index_free(RawIndex* x) {
    if (!x) return;
    Py_XDECREF(x->paths);
    free(x->bases);
    free(x->text);
    free(x->slots);
    free(x);
}

static void destroy(PyObject* capsule) { index_free((RawIndex*)PyCapsule_GetPointer(capsule, CAPSULE)); }

static long long find(const RawIndex* x, const char* text, size_t length, uint32_t hash) {
    const size_t mask = x->slot_count - 1;
    size_t at = hash & mask;
    for (;;) {
        const uint32_t slot = x->slots[at];
        const Base* b;
        if (!slot) return -1;
        b = &x->bases[slot - 1];
        if (b->hash == hash && b->length == length && !memcmp(x->text + b->offset, text, length)) return slot - 1;
        at = (at + 1) & mask;
    }
}

/* recording_index._base_of on a UTF-8 path: the name after the last separator, up to its last "." when that
 * is not the name's first character. */
static void base_of(const char* path, size_t length, size_t* start, size_t* end) {
    size_t i, s = 0, dot = (size_t)-1;
    for (i = 0; i < length; ++i)
        if (path[i] == '\\' || path[i] == '/') s = i + 1;
    for (i = s; i < length; ++i)
        if (path[i] == '.') dot = i;
    *start = s;
    *end = dot != (size_t)-1 && dot > s ? dot : length;
}

/* raw_index_new(paths) -> index, or NotImplemented */
PyObject* t98py_raw_index_new(PyObject* self, PyObject* paths) {
    RawIndex* x;
    Py_ssize_t n, i;
    size_t slots = 16, text_capacity = 0;
    PyObject* capsule;
    (void)self;
    if (!(x = (RawIndex*)calloc(1, sizeof(RawIndex)))) return PyErr_NoMemory();
    if (!(x->paths = PySequence_List(paths))) {
        index_free(x);
        return NULL;
    }
    n = PyList_Size(x->paths);
    if ((size_t)n >= 0xFFFFFFFFu) {
        index_free(x);
        return t98py_not_implemented();
    }
    while (slots < 2 * (size_t)n) slots *= 2;
    x->slots = (uint32_t*)calloc(slots, sizeof(uint32_t));
    x->bases = (Base*)malloc(((size_t)n ? (size_t)n : 1) * sizeof(Base));
    if (!x->slots || !x->bases) {
        index_free(x);
        return PyErr_NoMemory();
    }
    x->slot_count = slots;
    for (i = 0; i < n; ++i) {
        PyObject* path = PyList_GetItem(x->paths, i);
        const char* text;
        Py_ssize_t length;
        size_t start, end, base_length;
        uint32_t hash;
        long long found;
        if (!PyUnicode_Check(path)) {
            index_free(x);
            return t98py_not_implemented();
        }
        if (!(text = PyUnicode_AsUTF8AndSize(path, &length))) {   /* lone surrogates */
            PyErr_Clear();
            index_free(x);
            return t98py_not_implemented();
        }
        base_of(text, (size_t)length, &start, &end);
        base_length = end - start;
        hash = hash_of(text + start, base_length);
        found = find(x, text + start, base_length, hash);
        if (found >= 0) {                       /* the dict keeps the position, takes the later path */
            x->bases[found].path = (uint32_t)i;
            continue;
        }
        if (x->text_length + base_length > text_capacity) {
            size_t capacity = text_capacity ? 2 * text_capacity : 65536;
            char* grown;
            while (capacity < x->text_length + base_length) capacity *= 2;
            if (!(grown = (char*)realloc(x->text, capacity))) {
                index_free(x);
                return PyErr_NoMemory();
            }
            x->text = grown;
            text_capacity = capacity;
        }
        memcpy(x->text + x->text_length, text + start, base_length);
        {
            Base* b = &x->bases[x->count];
            size_t at = hash & (slots - 1);
            b->offset = (uint32_t)x->text_length;
            b->length = (uint32_t)base_length;
            b->hash = hash;
            b->path = (uint32_t)i;
            while (x->slots[at]) at = (at + 1) & (slots - 1);
            x->slots[at] = (uint32_t)(++x->count);
        }
        x->text_length += base_length;
    }
    {   /* no spare room: the index lives as long as the listing */
        char* text = (char*)realloc(x->text, x->text_length ? x->text_length : 1);
        Base* bases = (Base*)realloc(x->bases, (x->count ? x->count : 1) * sizeof(Base));
        if (text) x->text = text;
        if (bases) x->bases = bases;
    }
    if (!(capsule = PyCapsule_New(x, CAPSULE, destroy))) index_free(x);
    return capsule;
}

static RawIndex* index_of(PyObject* capsule) { return (RawIndex*)PyCapsule_GetPointer(capsule, CAPSULE); }

/* For maps_pool: 1 / 0 whether the base is in the index, -1 when capsule is no raw index (no error set). */
int t98ix_raw_index_has(PyObject* capsule, const char* text, size_t length) {
    RawIndex* x;
    if (!PyCapsule_IsValid(capsule, CAPSULE)) return -1;     /* does not fail: any other object */
    x = (RawIndex*)PyCapsule_GetPointer(capsule, CAPSULE);
    return find(x, text, length, hash_of(text, length)) >= 0;
}

/* raw_index_get(index, base) -> path or None */
PyObject* t98py_raw_index_get(PyObject* self, PyObject* args) {
    PyObject *capsule, *base, *path;
    RawIndex* x;
    const char* text;
    Py_ssize_t length;
    long long found;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO", &capsule, &base) || !(x = index_of(capsule))) return NULL;
    if (!PyUnicode_Check(base) || !(text = PyUnicode_AsUTF8AndSize(base, &length))) {
        PyErr_Clear();          /* no such base was indexed */
        Py_RETURN_NONE;
    }
    found = find(x, text, (size_t)length, hash_of(text, (size_t)length));
    if (found < 0) Py_RETURN_NONE;
    path = PyList_GetItem(x->paths, x->bases[found].path);
    Py_INCREF(path);
    return path;
}

/* raw_index_len(index) -> number of bases */
PyObject* t98py_raw_index_len(PyObject* self, PyObject* capsule) {
    RawIndex* x = index_of(capsule);
    (void)self;
    return x ? PyLong_FromSize_t(x->count) : NULL;
}

/* raw_index_items(index) -> ([base, ...], [path, ...]) in the dict's order */
PyObject* t98py_raw_index_items(PyObject* self, PyObject* capsule) {
    RawIndex* x = index_of(capsule);
    PyObject *keys, *values, *out;
    size_t i;
    (void)self;
    if (!x) return NULL;
    keys = PyList_New((Py_ssize_t)x->count);
    values = keys ? PyList_New((Py_ssize_t)x->count) : NULL;
    if (!values) {
        Py_XDECREF(keys);
        return NULL;
    }
    for (i = 0; i < x->count; ++i) {
        const Base* b = &x->bases[i];
        PyObject* key = PyUnicode_DecodeUTF8(x->text + b->offset, (Py_ssize_t)b->length, "strict");
        PyObject* path = PyList_GetItem(x->paths, b->path);
        if (!key) {
            Py_DECREF(keys);
            Py_DECREF(values);
            return NULL;
        }
        Py_INCREF(path);
        PyList_SetItem(keys, (Py_ssize_t)i, key);
        PyList_SetItem(values, (Py_ssize_t)i, path);
    }
    out = PyTuple_Pack(2, keys, values);
    Py_DECREF(keys);
    Py_DECREF(values);
    return out;
}

/* raw_index_memory(index) -> bytes held (the path list's own slots included, not the str it shares) */
PyObject* t98py_raw_index_memory(PyObject* self, PyObject* capsule) {
    RawIndex* x = index_of(capsule);
    (void)self;
    if (!x) return NULL;
    return PyLong_FromSize_t(sizeof(RawIndex) + x->count * sizeof(Base) + x->text_length
                             + x->slot_count * sizeof(uint32_t) + (size_t)PyList_Size(x->paths) * sizeof(void*));
}
