/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The recording index's maps owned in C (app/recording_index.py RecordingIndex._headers / _edus).
 *
 * The Python maps held one tuple of tuples per recording and one 16-key dict per summary: about 120 MB for
 * 106,000 recordings. Here each table is an insertion-ordered hash table (the dict's order rules: replacing keeps
 * the position, deleting and adding again moves to the end) whose records are cells: one tag byte and 8 bytes
 * per value. None, bools, int64 and floats are held as values; str values are kept as Python strings shared
 * through one intern map (station names repeat); any other value is kept as the Python object itself. A summary
 * dict is held as the tuple of its keys (its "shape", registered once) and its values in that order, and is made
 * again in the same key order when asked for; a value whose form the cells do not take (another length, a dict
 * subclass, more than 20 keys) is kept as the Python object the caller gave, as the dict held it.
 *
 * Python sees the tables through read-only Mapping views; every function here runs under the GIL. */
#include "settings_store_py.h"
#include "settings_store.h"
#include "index_codec.h"
#include <stdlib.h>
#include <string.h>

#define CAPSULE "t98.recording_maps"
#define HEADER_CELLS 5         /* size, mtime_ns, freq, csm, secret */
#define EDU_CELLS 22           /* size, mtime_ns and up to 20 summary values */
#define MAX_SHAPES 32

enum { C_NONE, C_FALSE, C_TRUE, C_INT, C_FLOAT, C_OBJ };
enum { R_EMPTY, R_CELLS, R_OBJECT };

typedef union {
    long long i;
    double f;
    PyObject* o;
} Cell;

typedef struct {
    char* key;   /* UTF-8, malloc'd; NULL once deleted */
    uint32_t length, hash;
} Entry;

typedef struct {
    Entry* entries;   /* insertion order; deleted ones stay until the table is rebuilt */
    size_t count, capacity, live;
    uint32_t* slots;  /* entry index + 1, 0 = empty */
    size_t mask;
    unsigned char* records;   /* parallel to entries: [kind][shape][tags...] padded to 8, then cells */
    size_t record_size, tags_size;
    unsigned cells;
} Table;

typedef struct {
    Table tables[2];   /* 0 headers, 1 edus */
    PyObject* strings; /* dict: str -> the same str (interned values) */
    PyObject* shapes[MAX_SHAPES];
    PyObject* templates[MAX_SHAPES];   /* dict.fromkeys(shape): copied, then filled (keeps the key order) */
    int shape_count;
} Maps;

/* ---- table ---------------------------------------------------------------------------------------------- */
static uint32_t hash_of(const char* key, size_t length) {   /* FNV-1a */
    uint32_t h = 2166136261u;
    size_t i;
    for (i = 0; i < length; ++i) h = (h ^ (unsigned char)key[i]) * 16777619u;
    return h;
}

static unsigned char* record(const Table* t, size_t i) { return t->records + i * t->record_size; }
static unsigned char* tags_of(unsigned char* r) { return r + 2; }
static Cell* cells_of(const Table* t, unsigned char* r) { return (Cell*)(r + t->tags_size); }

static void table_init(Table* t, unsigned cells) {
    memset(t, 0, sizeof *t);
    t->cells = cells;
    t->tags_size = (2 + cells + 7) & ~(size_t)7;
    t->record_size = t->tags_size + cells * sizeof(Cell);
}

static void record_clear(const Table* t, unsigned char* r) {
    unsigned char* tags = tags_of(r);
    Cell* cells = cells_of(t, r);
    unsigned i;
    for (i = 0; i < t->cells; ++i)
        if (tags[i] == C_OBJ) Py_CLEAR(cells[i].o);
    memset(r, 0, t->record_size);
}

static void table_free(Table* t) {
    size_t i;
    for (i = 0; i < t->count; ++i)
        if (t->entries[i].key) {
            record_clear(t, record(t, i));
            free(t->entries[i].key);
        }
    free(t->entries);
    free(t->slots);
    free(t->records);
    table_init(t, t->cells);
}

static long long find(const Table* t, const char* key, size_t length, uint32_t hash) {
    size_t slot;
    if (!t->slots) return -1;
    for (slot = hash & t->mask; t->slots[slot]; slot = (slot + 1) & t->mask) {
        const Entry* e = &t->entries[t->slots[slot] - 1];
        if (e->key && e->hash == hash && e->length == length && !memcmp(e->key, key, length))
            return (long long)(t->slots[slot] - 1);
    }
    return -1;
}

/* Drop deleted entries (keeping the order) and rehash for at least `need` live entries. */
static int rebuild(Table* t, size_t need) {
    size_t size = 16, i, j = 0, slot;
    uint32_t* slots;
    while (size < need * 3) size <<= 1;
    if (!(slots = (uint32_t*)calloc(size, sizeof(uint32_t)))) return -1;
    for (i = 0; i < t->count; ++i) {
        if (!t->entries[i].key) continue;
        if (i != j) {
            t->entries[j] = t->entries[i];
            memcpy(record(t, j), record(t, i), t->record_size);
        }
        for (slot = t->entries[j].hash & (size - 1); slots[slot]; slot = (slot + 1) & (size - 1)) {}
        slots[slot] = (uint32_t)(j + 1);
        ++j;
    }
    if (j < t->count) memset(record(t, j), 0, (t->count - j) * t->record_size);
    t->count = j;
    free(t->slots);
    t->slots = slots;
    t->mask = size - 1;
    return 0;
}

/* A new entry at the end (the key is not in the table); its record is empty. */
static long long append(Table* t, const char* key, size_t length, uint32_t hash) {
    size_t slot;
    char* copy;
    if (length > UINT32_MAX) return -1;
    if (!t->slots || (t->count + 1) * 2 > t->mask + 1) {
        if (rebuild(t, t->live + 1)) return -1;
    }
    if (t->count == t->capacity) {
        const size_t capacity = t->capacity ? t->capacity * 2 : 64;
        Entry* entries = (Entry*)realloc(t->entries, capacity * sizeof(Entry));
        unsigned char* records;
        if (!entries) return -1;
        t->entries = entries;
        if (!(records = (unsigned char*)realloc(t->records, capacity * t->record_size))) return -1;
        memset(records + t->capacity * t->record_size, 0, (capacity - t->capacity) * t->record_size);
        t->records = records;
        t->capacity = capacity;
    }
    if (!(copy = (char*)malloc(length ? length : 1))) return -1;
    memcpy(copy, key, length);
    t->entries[t->count].key = copy;
    t->entries[t->count].length = (uint32_t)length;
    t->entries[t->count].hash = hash;
    for (slot = hash & t->mask; t->slots[slot]; slot = (slot + 1) & t->mask) {}
    t->slots[slot] = (uint32_t)(t->count + 1);
    ++t->live;
    return (long long)t->count++;
}

static void remove_at(Table* t, size_t i) {
    record_clear(t, record(t, i));
    free(t->entries[i].key);
    t->entries[i].key = NULL;
    --t->live;
}

/* ---- cells ---------------------------------------------------------------------------------------------- */
static PyObject* interned(Maps* m, PyObject* text) {   /* new reference to the shared equal str */
    PyObject* found = PyDict_GetItemWithError(m->strings, text);
    if (found) return Py_NewRef(found);
    if (PyErr_Occurred() || PyDict_SetItem(m->strings, text, text) < 0) return NULL;
    return Py_NewRef(text);
}

static int cell_from_python(Maps* m, PyObject* v, unsigned char* tag, Cell* c) {
    if (v == Py_None) { *tag = C_NONE; return 0; }
    if (v == Py_True) { *tag = C_TRUE; return 0; }
    if (v == Py_False) { *tag = C_FALSE; return 0; }
    if (PyLong_CheckExact(v)) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(v, &overflow);
        if (x == -1 && PyErr_Occurred()) return -1;
        if (!overflow) {
            *tag = C_INT;
            c->i = x;
            return 0;
        }
    } else if (PyFloat_CheckExact(v)) {
        *tag = C_FLOAT;
        c->f = PyFloat_AsDouble(v);
        return 0;
    }
    if (!(c->o = PyUnicode_CheckExact(v) ? interned(m, v) : Py_NewRef(v))) return -1;
    *tag = C_OBJ;
    return 0;
}

static int cell_from_json(Maps* m, const SjValue* v, unsigned char* tag, Cell* c) {
    PyObject* object;
    switch (v->kind) {
    case SJ_NULL: *tag = C_NONE; return 0;
    case SJ_TRUE: *tag = C_TRUE; return 0;
    case SJ_FALSE: *tag = C_FALSE; return 0;
    case SJ_FLOAT: *tag = C_FLOAT; c->f = v->number; return 0;
    case SJ_INT:
        if (!v->big) {
            *tag = C_INT;
            c->i = v->integer;
            return 0;
        }
        break;
    default: break;
    }
    if (!(object = t98py_to_python(v))) return -1;
    if (PyUnicode_CheckExact(object)) {
        PyObject* shared = interned(m, object);
        Py_DECREF(object);
        if (!(object = shared)) return -1;
    }
    *tag = C_OBJ;
    c->o = object;
    return 0;
}

static PyObject* cell_object(unsigned char tag, const Cell* c) {
    switch (tag) {
    case C_NONE: return Py_NewRef(Py_None);
    case C_TRUE: return Py_NewRef(Py_True);
    case C_FALSE: return Py_NewRef(Py_False);
    case C_INT: return PyLong_FromLongLong(c->i);
    case C_FLOAT: return PyFloat_FromDouble(c->f);
    default: return Py_NewRef(c->o);
    }
}

static PyObject* cells_tuple(unsigned char* tags, Cell* cells, unsigned n) {
    PyObject* tuple = PyTuple_New(n);
    unsigned i;
    if (!tuple) return NULL;
    for (i = 0; i < n; ++i) {
        PyObject* item = cell_object(tags[i], &cells[i]);
        if (!item) {
            Py_DECREF(tuple);
            return NULL;
        }
        PyTuple_SetItem(tuple, i, item);
    }
    return tuple;
}

/* ---- records as the Python maps held them ------------------------------------------------------------ */
static PyObject* summary_dict(Maps* m, int shape_index, unsigned char* tags, Cell* cells);
/* headers: ((size, mtime_ns), (freq, csm, secret)); edus: ((size, mtime_ns), summary dict) */
static PyObject* value_of(Maps* m, int which, size_t i) {
    Table* t = &m->tables[which];
    unsigned char* r = record(t, i);
    unsigned char* tags = tags_of(r);
    Cell* cells = cells_of(t, r);
    PyObject *stamp, *rest = NULL, *out;
    if (r[0] == R_OBJECT) return Py_NewRef(cells[0].o);
    if (!(stamp = cells_tuple(tags, cells, 2))) return NULL;
    if (which == 0) {
        rest = cells_tuple(tags + 2, cells + 2, 3);
    } else {
        rest = summary_dict(m, r[1], tags + 2, cells + 2);
    }
    if (!rest) {
        Py_DECREF(stamp);
        return NULL;
    }
    out = PyTuple_Pack(2, stamp, rest);
    Py_DECREF(stamp);
    Py_DECREF(rest);
    return out;
}

/* The summary dict of a shape's values, in the shape's key order. */
static PyObject* summary_dict(Maps* m, int shape_index, unsigned char* tags, Cell* cells) {
    PyObject* shape = m->shapes[shape_index];
    const Py_ssize_t n = PyTuple_Size(shape);
    PyObject* rest;
    Py_ssize_t k;
    if (!m->templates[shape_index]) {
        if (!(m->templates[shape_index] = PyDict_New())) return NULL;
        for (k = 0; k < n; ++k)
            if (PyDict_SetItem(m->templates[shape_index], PyTuple_GetItem(shape, k), Py_None) < 0) {
                Py_CLEAR(m->templates[shape_index]);
                return NULL;
            }
    }
    if (!(rest = PyDict_Copy(m->templates[shape_index]))) return NULL;
    for (k = 0; k < n; ++k) {
        PyObject* item = cell_object(tags[k], &cells[k]);
        if (!item || PyDict_SetItem(rest, PyTuple_GetItem(shape, k), item) < 0) {
            Py_XDECREF(item);
            Py_DECREF(rest);
            return NULL;
        }
        Py_DECREF(item);
    }
    return rest;
}

static int shape_index(Maps* m, PyObject* summary) {   /* the summary's key tuple registered; -1 error, -2 none */
    PyObject* keys = PyDict_Keys(summary), *shape;
    Py_ssize_t n, k;
    int i;
    if (!keys) return -1;
    n = PyList_Size(keys);
    if (n > EDU_CELLS - 2) {
        Py_DECREF(keys);
        return -2;
    }
    for (k = 0; k < n; ++k)
        if (!PyUnicode_CheckExact(PyList_GetItem(keys, k))) {
            Py_DECREF(keys);
            return -2;
        }
    shape = PyList_AsTuple(keys);
    Py_DECREF(keys);
    if (!shape) return -1;
    for (i = 0; i < m->shape_count; ++i) {
        const int same = PyObject_RichCompareBool(m->shapes[i], shape, Py_EQ);
        if (same < 0) {
            Py_DECREF(shape);
            return -1;
        }
        if (same) {
            Py_DECREF(shape);
            return i;
        }
    }
    if (m->shape_count == MAX_SHAPES) {
        Py_DECREF(shape);
        return -2;
    }
    m->shapes[m->shape_count] = shape;
    return m->shape_count++;
}

/* Store `value` as the record (cleared first); 0 or -1. */
static int set_record(Maps* m, int which, size_t i, PyObject* value) {
    Table* t = &m->tables[which];
    unsigned char* r = record(t, i);
    unsigned char* tags = tags_of(r);
    Cell* cells = cells_of(t, r);
    PyObject *stamp, *rest;
    record_clear(t, r);
    if (PyTuple_CheckExact(value) && PyTuple_Size(value) == 2) {
        stamp = PyTuple_GetItem(value, 0);
        rest = PyTuple_GetItem(value, 1);
        if (PyTuple_CheckExact(stamp) && PyTuple_Size(stamp) == 2) {
            int shape = 0;
            Py_ssize_t n = 0, k;
            if (which == 0 && PyTuple_CheckExact(rest) && PyTuple_Size(rest) == 3) {
                n = 3;
            } else if (which == 1 && PyDict_CheckExact(rest)) {
                if ((shape = shape_index(m, rest)) == -1) return -1;
                n = shape >= 0 ? PyTuple_Size(m->shapes[shape]) : -1;
            } else {
                n = -1;
            }
            if (n >= 0) {
                r[0] = R_CELLS;
                r[1] = (unsigned char)shape;
                for (k = 0; k < 2; ++k)
                    if (cell_from_python(m, PyTuple_GetItem(stamp, k), &tags[k], &cells[k])) goto failed;
                for (k = 0; k < n; ++k) {
                    PyObject* item = which == 0 ? PyTuple_GetItem(rest, k)
                                                : PyDict_GetItemWithError(rest, PyTuple_GetItem(m->shapes[shape], k));
                    if (!item || cell_from_python(m, item, &tags[2 + k], &cells[2 + k])) goto failed;
                }
                return 0;
            }
        }
    }
    r[0] = R_OBJECT;
    tags[0] = C_OBJ;
    cells[0].o = Py_NewRef(value);
    return 0;
failed:
    if (!PyErr_Occurred()) PyErr_SetString(PyExc_KeyError, "summary changed while stored");
    record_clear(t, r);
    return -1;
}

/* ---- Python functions ------------------------------------------------------------------------------- */
static void maps_free(Maps* m) {
    int i;
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
    Py_XDECREF(m->strings);
    for (i = 0; i < m->shape_count; ++i) {
        Py_XDECREF(m->shapes[i]);
        Py_XDECREF(m->templates[i]);
    }
    free(m);
}

static void destroy(PyObject* capsule) {
    Maps* m = (Maps*)PyCapsule_GetPointer(capsule, CAPSULE);
    if (m) maps_free(m);
}

static Maps* maps_of(PyObject* capsule) { return (Maps*)PyCapsule_GetPointer(capsule, CAPSULE); }

static int key_of(PyObject* base, const char** key, Py_ssize_t* length) {
    if (!PyUnicode_Check(base)) return 0;
    if (!(*key = PyUnicode_AsUTF8AndSize(base, length))) {
        PyErr_Clear();   /* a lone surrogate: never stored (the loader decodes with surrogatepass: see below) */
        return 0;
    }
    return 1;
}

/* maps_new(summary_shape) -> handle; summary_shape = EDU_FIELDS + ("crc_pct",), the loaded summaries' keys */
PyObject* t98py_maps_new(PyObject* self, PyObject* shape) {
    Maps* m;
    PyObject* capsule;
    Py_ssize_t i;
    (void)self;
    if (!PyTuple_CheckExact(shape) || PyTuple_Size(shape) > EDU_CELLS - 2) {
        PyErr_SetString(PyExc_ValueError, "Expected the summary key tuple");
        return NULL;
    }
    for (i = 0; i < PyTuple_Size(shape); ++i)
        if (!PyUnicode_CheckExact(PyTuple_GetItem(shape, i))) {
            PyErr_SetString(PyExc_ValueError, "Expected the summary key tuple");
            return NULL;
        }
    if (!(m = (Maps*)calloc(1, sizeof(Maps)))) return PyErr_NoMemory();
    table_init(&m->tables[0], HEADER_CELLS);
    table_init(&m->tables[1], EDU_CELLS);
    if (!(m->strings = PyDict_New())) {
        free(m);
        return NULL;
    }
    m->shapes[0] = Py_NewRef(shape);
    m->shape_count = 1;
    if (!(capsule = PyCapsule_New(m, CAPSULE, destroy))) maps_free(m);
    return capsule;
}

static int which_of(int which) {
    if (which == 0 || which == 1) return 1;
    PyErr_SetString(PyExc_ValueError, "Expected table 0 or 1");
    return 0;
}

/* maps_len(handle, which) */
PyObject* t98py_maps_len(PyObject* self, PyObject* args) {
    PyObject* capsule;
    int which;
    Maps* m;
    (void)self;
    if (!PyArg_ParseTuple(args, "Oi", &capsule, &which) || !which_of(which) || !(m = maps_of(capsule))) return NULL;
    return PyLong_FromSize_t(m->tables[which].live);
}

/* maps_keys(handle, which) -> [base, ...] in insertion order */
PyObject* t98py_maps_keys(PyObject* self, PyObject* args) {
    PyObject *capsule, *list;
    int which;
    Maps* m;
    size_t i, k = 0;
    (void)self;
    if (!PyArg_ParseTuple(args, "Oi", &capsule, &which) || !which_of(which) || !(m = maps_of(capsule))) return NULL;
    if (!(list = PyList_New((Py_ssize_t)m->tables[which].live))) return NULL;
    for (i = 0; i < m->tables[which].count; ++i) {
        const Entry* e = &m->tables[which].entries[i];
        PyObject* key;
        if (!e->key) continue;
        if (!(key = PyUnicode_DecodeUTF8(e->key, e->length, "surrogatepass"))) {
            Py_DECREF(list);
            return NULL;
        }
        PyList_SetItem(list, (Py_ssize_t)k++, key);
    }
    return list;
}

static long long lookup(Maps* m, int which, PyObject* base) {   /* -1 absent (no error), -2 error */
    const char* key;
    Py_ssize_t length;
    if (!key_of(base, &key, &length)) return -1;
    return find(&m->tables[which], key, (size_t)length, hash_of(key, (size_t)length));
}

/* maps_get(handle, which, base) -> the value as the dict held it, or None */
PyObject* t98py_maps_get(PyObject* self, PyObject* args) {
    PyObject *capsule, *base;
    int which;
    Maps* m;
    long long i;
    (void)self;
    if (!PyArg_ParseTuple(args, "OiO", &capsule, &which, &base) || !which_of(which) || !(m = maps_of(capsule)))
        return NULL;
    if ((i = lookup(m, which, base)) < 0) Py_RETURN_NONE;
    return value_of(m, which, (size_t)i);
}

/* maps_lookup(handle, which, base, stamp) -> value[1] when value[0] == stamp, else None (header / edu_summary) */
PyObject* t98py_maps_lookup(PyObject* self, PyObject* args) {
    PyObject *capsule, *base, *stamp, *value, *out;
    int which, same;
    Maps* m;
    long long i;
    (void)self;
    if (!PyArg_ParseTuple(args, "OiOO", &capsule, &which, &base, &stamp) || !which_of(which) || !(m = maps_of(capsule)))
        return NULL;
    if ((i = lookup(m, which, base)) < 0) Py_RETURN_NONE;
    {   /* the common case without making the value: exact int stamps against int cells */
        Table* t = &m->tables[which];
        unsigned char* r = record(t, (size_t)i);
        if (r[0] == R_CELLS && PyTuple_CheckExact(stamp) && PyTuple_Size(stamp) == 2) {
            unsigned char* tags = tags_of(r);
            Cell* cells = cells_of(t, r);
            int k, plain = 1;
            for (k = 0; k < 2 && plain; ++k) {
                PyObject* part = PyTuple_GetItem(stamp, k);
                int overflow = 0;
                long long x;
                if (tags[k] != C_INT || !PyLong_CheckExact(part)) {
                    plain = 0;
                    break;
                }
                x = PyLong_AsLongLongAndOverflow(part, &overflow);
                if (x == -1 && PyErr_Occurred()) return NULL;
                if (overflow || x != cells[k].i) Py_RETURN_NONE;
            }
            if (plain) {
                if (which == 0) return cells_tuple(tags + 2, cells + 2, 3);
                return summary_dict(m, r[1], tags + 2, cells + 2);
            }
        }
    }
    if (!(value = value_of(m, which, (size_t)i))) return NULL;
    if (!PyTuple_Check(value) || PyTuple_Size(value) < 2) {   /* entry[0] == stamp on an odd object: Python's rules */
        PyObject* first = PySequence_GetItem(value, 0);
        same = first ? PyObject_RichCompareBool(first, stamp, Py_EQ) : -1;
        Py_XDECREF(first);
        out = same > 0 ? PySequence_GetItem(value, 1) : same == 0 ? Py_NewRef(Py_None) : NULL;
        Py_DECREF(value);
        return out;
    }
    {
        PyObject* compared = PyObject_RichCompare(PyTuple_GetItem(value, 0), stamp, Py_EQ);
        same = compared ? PyObject_IsTrue(compared) : -1;
        Py_XDECREF(compared);
    }
    out = same > 0 ? Py_NewRef(PyTuple_GetItem(value, 1)) : same == 0 ? Py_NewRef(Py_None) : NULL;
    Py_DECREF(value);
    return out;
}

/* maps_put(handle, which, base, value) -> True when the stored value changed (self._x.get(base) != value) */
PyObject* t98py_maps_put(PyObject* self, PyObject* args) {
    PyObject *capsule, *base, *value;
    int which;
    Maps* m;
    long long i;
    const char* key;
    Py_ssize_t length;
    (void)self;
    if (!PyArg_ParseTuple(args, "OiOO", &capsule, &which, &base, &value) || !which_of(which) || !(m = maps_of(capsule)))
        return NULL;
    if (!PyUnicode_CheckExact(base) || !key_of(base, &key, &length)) {
        PyErr_SetString(PyExc_TypeError, "Expected a recording base name");
        return NULL;
    }
    i = find(&m->tables[which], key, (size_t)length, hash_of(key, (size_t)length));
    if (i >= 0) {
        PyObject* old = value_of(m, which, (size_t)i);
        PyObject* differs;
        int changed;
        if (!old) return NULL;
        differs = PyObject_RichCompare(old, value, Py_NE);
        Py_DECREF(old);
        if (!differs) return NULL;
        changed = PyObject_IsTrue(differs);
        Py_DECREF(differs);
        if (changed < 0) return NULL;
        if (!changed) Py_RETURN_FALSE;
    } else if ((i = append(&m->tables[which], key, (size_t)length, hash_of(key, (size_t)length))) < 0) {
        return PyErr_NoMemory();
    }
    if (set_record(m, which, (size_t)i, value)) {
        remove_at(&m->tables[which], (size_t)i);   /* as a failed dict store: the old value is gone only here */
        return NULL;
    }
    Py_RETURN_TRUE;
}

/* maps_clear(handle) */
PyObject* t98py_maps_clear(PyObject* self, PyObject* capsule) {
    Maps* m = maps_of(capsule);
    (void)self;
    if (!m) return NULL;
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
    Py_RETURN_NONE;
}

/* maps_fill(handle, headers, edus): the maps from dicts (the reference loader), replacing everything */
PyObject* t98py_maps_fill(PyObject* self, PyObject* args) {
    PyObject *capsule, *dicts[2], *base, *value;
    Maps* m;
    int which;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO!O!", &capsule, &PyDict_Type, &dicts[0], &PyDict_Type, &dicts[1]) ||
        !(m = maps_of(capsule)))
        return NULL;
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
    for (which = 0; which < 2; ++which) {
        Py_ssize_t position = 0;
        while (PyDict_Next(dicts[which], &position, &base, &value)) {
            const char* key;
            Py_ssize_t length;
            long long i;
            if (!PyUnicode_CheckExact(base) || !key_of(base, &key, &length)) {
                PyErr_SetString(PyExc_TypeError, "Expected recording base names");
                goto failed;
            }
            if ((i = append(&m->tables[which], key, (size_t)length, hash_of(key, (size_t)length))) < 0) {
                PyErr_NoMemory();
                goto failed;
            }
            if (set_record(m, which, (size_t)i, value)) goto failed;
        }
    }
    Py_RETURN_NONE;
failed:
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
    return NULL;
}

/* maps_prune(handle, keep) -> how many entries were removed (`base not in keep`, headers then edus) */
PyObject* t98py_maps_prune(PyObject* self, PyObject* args) {
    PyObject *capsule, *keep;
    Maps* m;
    size_t removed = 0, i;
    int which;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO", &capsule, &keep) || !(m = maps_of(capsule))) return NULL;
    for (which = 0; which < 2; ++which) {
        Table* t = &m->tables[which];
        for (i = 0; i < t->count; ++i) {
            PyObject* key;
            int kept;
            if (!t->entries[i].key) continue;
            if (!(key = PyUnicode_DecodeUTF8(t->entries[i].key, t->entries[i].length, "surrogatepass"))) return NULL;
            kept = PySequence_Contains(keep, key);
            Py_DECREF(key);
            if (kept < 0) return NULL;
            if (!kept) {
                remove_at(t, i);
                ++removed;
            }
        }
    }
    return PyLong_FromSize_t(removed);
}

/* maps_pool(handle, raw_files or None) -> {(freq, uc): [base, ...]}: RecordingIndex.pool_candidates' map */
PyObject* t98py_maps_pool(PyObject* self, PyObject* args) {
    PyObject *capsule, *raw_files, *grouped;
    Maps* m;
    Table *headers, *edus;
    size_t i;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO", &capsule, &raw_files) || !(m = maps_of(capsule))) return NULL;
    headers = &m->tables[0];
    edus = &m->tables[1];
    if (!(grouped = PyDict_New())) return NULL;
    for (i = 0; i < headers->count; ++i) {
        const Entry* e = &headers->entries[i];
        unsigned char* r;
        PyObject *base = NULL, *header = NULL, *edu = NULL, *uc = NULL, *group = NULL, *list;
        long long j;
        int secret, ok = 0;
        if (!e->key) continue;
        r = record(headers, i);
        /* header[2] is not True */
        if (r[0] == R_CELLS) {
            secret = tags_of(r)[4] == C_TRUE;
        } else {
            PyObject* value = cells_of(headers, r)[0].o;
            PyObject* info = PySequence_GetItem(value, 1);
            PyObject* flag = info ? PySequence_GetItem(info, 2) : NULL;
            Py_XDECREF(info);
            if (!flag) goto failed;
            secret = flag == Py_True;
            Py_DECREF(flag);
        }
        if (!secret) continue;
        j = find(edus, e->key, e->length, e->hash);
        if (j < 0) continue;
        if (!(base = PyUnicode_DecodeUTF8(e->key, e->length, "surrogatepass"))) goto failed;
        if (raw_files != Py_None) {
            int present = t98ix_raw_index_has(raw_files, e->key, e->length);    /* the C inventory itself */
            if (present < 0) present = PySequence_Contains(raw_files, base);
            if (present < 0) goto loop_failed;
            if (!present) goto next;
        }
        {   /* uc = edu[1].get("uc"); type(uc) is int and 0 <= uc <= 511 */
            unsigned char* er = record(edus, (size_t)j);
            long long value = -1;
            int plain = 0;
            if (er[0] == R_CELLS) {
                PyObject* shape = m->shapes[er[1]];
                Py_ssize_t k, n = PyTuple_Size(shape);
                plain = 1;
                for (k = 0; k < n; ++k)
                    if (PyUnicode_CompareWithASCIIString(PyTuple_GetItem(shape, k), "uc") == 0) break;
                if (k == n) goto next;   /* .get: None */
                if (tags_of(er)[2 + k] != C_INT) {
                    if (tags_of(er)[2 + k] != C_OBJ) goto next;
                    uc = Py_NewRef(cells_of(edus, er)[2 + k].o);
                    plain = 0;
                } else {
                    value = cells_of(edus, er)[2 + k].i;
                }
            }
            if (!plain) {
                if (!uc) {
                    PyObject* summary;
                    if (!(edu = value_of(m, 1, (size_t)j))) goto loop_failed;
                    if (!(summary = PySequence_GetItem(edu, 1))) goto loop_failed;
                    uc = PyObject_CallMethod(summary, "get", "s", "uc");
                    Py_DECREF(summary);
                    if (!uc) goto loop_failed;
                }
                if (!PyLong_CheckExact(uc)) goto next;
                {
                    int overflow = 0;
                    value = PyLong_AsLongLongAndOverflow(uc, &overflow);
                    if (value == -1 && PyErr_Occurred()) goto loop_failed;
                    if (overflow) goto next;
                }
                Py_CLEAR(uc);
            }
            if (value < 0 || value > 511) goto next;
            if (!(uc = PyLong_FromLongLong(value))) goto loop_failed;
        }
        {   /* grouped.setdefault((header[0], uc), []).append(base) */
            PyObject* frequency;
            if (r[0] == R_CELLS) {
                frequency = cell_object(tags_of(r)[2], &cells_of(headers, r)[2]);
            } else {
                PyObject* info = PySequence_GetItem(cells_of(headers, r)[0].o, 1);
                frequency = info ? PySequence_GetItem(info, 0) : NULL;
                Py_XDECREF(info);
            }
            if (!frequency) goto loop_failed;
            group = PyTuple_Pack(2, frequency, uc);
            Py_DECREF(frequency);
            if (!group) goto loop_failed;
            list = PyDict_GetItemWithError(grouped, group);
            if (!list) {
                if (PyErr_Occurred() || !(list = PyList_New(0))) goto loop_failed;
                if (PyDict_SetItem(grouped, group, list) < 0) {
                    Py_DECREF(list);
                    goto loop_failed;
                }
                Py_DECREF(list);
            }
            if (PyList_Append(list, base) < 0) goto loop_failed;
        }
    next:
        ok = 1;
    loop_failed:
        Py_XDECREF(base);
        Py_XDECREF(header);
        Py_XDECREF(edu);
        Py_XDECREF(uc);
        Py_XDECREF(group);
        if (!ok) goto failed;
    }
    return grouped;
failed:
    Py_DECREF(grouped);
    return NULL;
}

/* ---- loading straight into the maps --------------------------------------------------------------------- */
typedef struct {
    Py_ssize_t full, v3, v4, tot, okc;
    long version;
    const char* stale;
} Rules;

static int cell_json_at(Maps* m, Table* t, unsigned char* r, unsigned k, const SjValue* v) {
    return cell_from_json(m, v, &tags_of(r)[k], &cells_of(t, r)[k]);
}

/* One record; 0 done, 1 NotImplemented, -1 exception (RecordingIndex._load's rules, as index_codec_py.c). */
static int load_record(Maps* m, const SjMember* member, const Rules* rules) {
    const SjValue* entry = &member->value;
    const char* base = sj_key(member);
    const size_t length = member->key_length;
    const uint32_t hash = hash_of(base, length);
    const SjValue *r, *e, *a;
    size_t c;
    if (entry->kind != SJ_OBJECT) return 1;
    for (c = 0; c + 1 < length; ++c)   /* a lone surrogate in the name: the maps key UTF-8; Python reads it */
        if ((unsigned char)base[c] == 0xed && ((unsigned char)base[c + 1] & 0xe0) == 0xa0) return 1;
    r = sj_get(entry, "r", 1);
    e = sj_get(entry, "e", 1);
    a = sj_get(entry, "a", 1);
    (void)a;   /* analysis records stay in the Python dict (the caller reads them from the same document) */
    if (r && t98ix_truthy(r) && (r->kind != SJ_ARRAY || r->count < 5)) return 1;
    if (r && t98ix_truthy(r)) {
        Table* t = &m->tables[0];
        long long i = find(t, base, length, hash);
        unsigned char* rec;
        unsigned k;
        if (i < 0 && (i = append(t, base, length, hash)) < 0) return PyErr_NoMemory(), -1;
        rec = record(t, (size_t)i);
        record_clear(t, rec);
        rec[0] = R_CELLS;
        for (k = 0; k < 5; ++k)
            if (cell_json_at(m, t, rec, k, &r->items[k])) return -1;
    }
    if (e && t98ix_truthy(e) &&
        (rules->version == 5 || (rules->version == 4 && !t98ix_ends_with(base, length, "_ralcwi")) ||
         ((rules->version == 2 || rules->version == 3) && t98ix_prefix_before(base, length, rules->stale)))) {
        Table* t = &m->tables[1];
        const Py_ssize_t n = (Py_ssize_t)e->count - 2;
        double tot = 0, okc = 0;
        long long i;
        unsigned char* rec;
        Py_ssize_t k;
        if (e->kind != SJ_ARRAY || e->count < 2) return 1;
        if (n != rules->v3 && n != rules->v4 && n != rules->full) return 1;
        {   /* crc_pct = 100.0 * okc / tot if tot else None: decide before storing anything */
            const SjValue* total = &e->items[2 + rules->tot];
            if (t98ix_truthy(total) && (!t98ix_number(total, &tot) || !t98ix_number(&e->items[2 + rules->okc], &okc)))
                return 1;
        }
        i = find(t, base, length, hash);
        if (i < 0 && (i = append(t, base, length, hash)) < 0) return PyErr_NoMemory(), -1;
        rec = record(t, (size_t)i);
        record_clear(t, rec);
        rec[0] = R_CELLS;
        rec[1] = 0;   /* EDU_FIELDS + ("crc_pct",) */
        if (cell_json_at(m, t, rec, 0, &e->items[0]) || cell_json_at(m, t, rec, 1, &e->items[1])) return -1;
        for (k = 0; k < rules->full; ++k) {
            unsigned char* tag = &tags_of(rec)[2 + k];
            if (k < n) {
                if (cell_json_at(m, t, rec, (unsigned)(2 + k), &e->items[2 + k])) return -1;
            } else {
                *tag = n == rules->v3 && k == rules->v3 + 1 ? C_FALSE : C_NONE;   /* (sec, ext, rsec) */
            }
        }
        {
            const SjValue* total = &e->items[2 + rules->tot];
            unsigned char* tag = &tags_of(rec)[2 + rules->full];
            if (!t98ix_truthy(total)) {
                *tag = C_NONE;
            } else {
                *tag = C_FLOAT;
                cells_of(t, rec)[2 + rules->full].f = 100.0 * okc / tot;
            }
        }
    }
    return 0;
}

/* maps_load(handle, path, fields, v3_length, v4_length, version, stale_from)
 * -> (analysis dict, dirty) with the maps filled; None when the file cannot be read (nothing loaded);
 * NotImplemented when the reference must read it (the maps are left empty). */
PyObject* t98py_maps_load(PyObject* self, PyObject* args) {
    PyObject *capsule, *path, *fields, *analysis = NULL, *out = NULL;
    Maps* m;
    Rules rules;
    long current;
    wchar_t* wide;
    char* data = NULL;
    size_t size = 0;
    unsigned long error;
    int status;
    SjValue root = sj_null();
    const SjValue *version, *records;
    Py_ssize_t i;
    (void)self;
    if (!PyArg_ParseTuple(args, "OUO!nnls", &capsule, &path, &PyTuple_Type, &fields, &rules.v3, &rules.v4, &current,
                          &rules.stale) ||
        !(m = maps_of(capsule)))
        return NULL;
    if (current != 5) return t98py_not_implemented();
    rules.full = PyTuple_Size(fields);
    rules.tot = rules.okc = -1;
    for (i = 0; i < rules.full; ++i) {
        PyObject* name = PyTuple_GetItem(fields, i);
        if (PyUnicode_CompareWithASCIIString(name, "tot") == 0) rules.tot = i;
        if (PyUnicode_CompareWithASCIIString(name, "okc") == 0) rules.okc = i;
    }
    if (rules.tot < 0 || rules.okc < 0 || rules.tot >= rules.v3 || rules.okc >= rules.v3 || rules.v3 > rules.v4 ||
        rules.v4 > rules.full || rules.full + 1 != PyTuple_Size(m->shapes[0]) ||
        PyUnicode_CompareWithASCIIString(PyTuple_GetItem(m->shapes[0], rules.full), "crc_pct") != 0)
        return t98py_not_implemented();
    for (i = 0; i < rules.full; ++i) {   /* the registered shape must be these fields and crc_pct */
        const int same = PyObject_RichCompareBool(PyTuple_GetItem(fields, i), PyTuple_GetItem(m->shapes[0], i), Py_EQ);
        if (same <= 0) return same < 0 ? NULL : t98py_not_implemented();
    }
    if (!(wide = t98py_wide_path(path))) return NULL;
    Py_BEGIN_ALLOW_THREADS
    error = t98s_read_file(wide, &data, &size);
    status = error ? SJ_OK : sj_parse(data, size, &root);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    free(data);
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
    if (error) Py_RETURN_NONE;
    if (status == SJ_NOMEM) return PyErr_NoMemory();
    if (status) return t98py_not_implemented();
    if (!(analysis = PyDict_New())) goto failed;
    if (root.kind != SJ_OBJECT) goto reference;
    version = sj_get(&root, "version", 7);
    if (version && version->kind != SJ_INT) goto reference;
    if (!version || version->big || version->integer < 1 || version->integer > 5) {
        out = Py_BuildValue("(OO)", analysis, Py_False);
        goto finished;
    }
    rules.version = (long)version->integer;
    records = sj_get(&root, "records", 7);
    if (records && records->kind != SJ_OBJECT) goto reference;
    for (i = 0; records && i < (Py_ssize_t)records->count; ++i) {
        const SjMember* member = &records->members[i];
        const SjValue* a;
        const SjValue one = sj_int(1);
        const int result = load_record(m, member, &rules);
        if (result > 0) goto reference;
        if (result < 0) goto failed;
        /* isinstance(a, list) and len(a) == 4 and a[3] == 1 and isinstance(a[2], dict) */
        a = member->value.kind == SJ_OBJECT ? sj_get(&member->value, "a", 1) : NULL;
        if (a && a->kind == SJ_ARRAY && a->count == 4 && sj_equal(&a->items[3], &one) && a->items[2].kind == SJ_OBJECT) {
            PyObject *key = PyUnicode_DecodeUTF8(sj_key(member), (Py_ssize_t)member->key_length, "surrogatepass");
            PyObject* value = key ? t98py_to_python(a) : NULL;
            const int ok = value && PyDict_SetItem(analysis, key, value) >= 0;
            Py_XDECREF(key);
            Py_XDECREF(value);
            if (!ok) goto failed;
        }
    }
    out = Py_BuildValue("(OO)", analysis, rules.version != 5 ? Py_True : Py_False);
    goto finished;
reference:
    out = t98py_not_implemented();
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
    goto finished;
failed:
    out = NULL;
    table_free(&m->tables[0]);
    table_free(&m->tables[1]);
finished:
    Py_XDECREF(analysis);
    sj_free(&root);
    return out;
}

/* ---- writing from the maps ------------------------------------------------------------------------------ */
static int put_cell(SjBuffer* out, unsigned char tag, const Cell* c, int* first) {
    SjValue v;
    PyObject* object;
    int result;
    switch (tag) {
    case C_NONE: v = sj_null(); break;
    case C_TRUE: v = sj_bool(1); break;
    case C_FALSE: v = sj_bool(0); break;
    case C_INT: v = sj_int(c->i); break;
    default:   /* floats and objects as json.dumps writes their Python objects */
        if (!(object = cell_object(tag, c))) return T98PY_FAILED;
        result = t98ix_put_item(out, object, first);
        Py_DECREF(object);
        return result;
    }
    if ((!*first && sj_append_raw(out, ",", 1)) || sj_append_value(out, &v, SJ_TIGHT, 0, 0))
        return PyErr_NoMemory(), T98PY_FAILED;
    *first = 0;
    return T98PY_CONVERTED;
}

/* "base":{...} of entry i of table `which` (the others looked up by key); T98PY_* */
static int put_entry(Maps* m, SjBuffer* out, const Entry* e, long long h, long long d, PyObject* analysis_map,
                     PyObject* fields, Py_ssize_t* positions[MAX_SHAPES], int* first) {
    PyObject* base = PyUnicode_DecodeUTF8(e->key, e->length, "surrogatepass");
    PyObject *analysis = NULL, *header = NULL, *edu = NULL;
    unsigned char *hr = h >= 0 ? record(&m->tables[0], (size_t)h) : NULL;
    unsigned char *er = d >= 0 ? record(&m->tables[1], (size_t)d) : NULL;
    int result = T98PY_FAILED, members = 0, k;
    if (!base) return T98PY_FAILED;
    analysis = PyDict_GetItemWithError(analysis_map, base);
    if (!analysis && PyErr_Occurred()) goto done;
    if ((hr && hr[0] == R_OBJECT) || (er && er[0] == R_OBJECT) ||
        (er && er[0] == R_CELLS && !positions[er[1]])) {   /* the Python objects' writer */
        if (hr && !(header = value_of(m, 0, (size_t)h))) goto done;
        if (er && !(edu = value_of(m, 1, (size_t)d))) goto done;
        result = t98ix_put_record(out, base, header, edu, analysis, fields, first);
        goto done;
    }
    if ((!*first && sj_append_raw(out, ",", 1)) || sj_append_string(out, e->key, e->length) || sj_append_raw(out, ":{", 2))
        goto nomem;
    *first = 0;
    if (hr) {
        int item_first = 1;
        if (sj_append_raw(out, "\"r\":[", 5)) goto nomem;
        for (k = 0; k < HEADER_CELLS; ++k)
            if ((result = put_cell(out, tags_of(hr)[k], &cells_of(&m->tables[0], hr)[k], &item_first))) goto done;
        if (sj_append_raw(out, "]", 1)) goto nomem;
        ++members;
    }
    if (er) {   /* [*stamp, *(summary[k] for k in EDU_FIELDS)] */
        int item_first = 1;
        const Py_ssize_t* at = positions[er[1]];
        Py_ssize_t f;
        if ((members && sj_append_raw(out, ",", 1)) || sj_append_raw(out, "\"e\":[", 5)) goto nomem;
        for (k = 0; k < 2; ++k)
            if ((result = put_cell(out, tags_of(er)[k], &cells_of(&m->tables[1], er)[k], &item_first))) goto done;
        for (f = 0; f < PyTuple_Size(fields); ++f)
            if ((result = put_cell(out, tags_of(er)[2 + at[f]], &cells_of(&m->tables[1], er)[2 + at[f]], &item_first)))
                goto done;
        if (sj_append_raw(out, "]", 1)) goto nomem;
        ++members;
    }
    if (analysis) {
        int item_first = 1;
        if ((members && sj_append_raw(out, ",", 1)) || sj_append_raw(out, "\"a\":", 4)) goto nomem;
        if ((result = t98ix_put_item(out, analysis, &item_first))) goto done;
    }
    result = sj_append_raw(out, "}", 1) ? (PyErr_NoMemory(), T98PY_FAILED) : T98PY_CONVERTED;
    goto done;
nomem:
    PyErr_NoMemory();
    result = T98PY_FAILED;
done:
    Py_DECREF(base);
    Py_XDECREF(header);
    Py_XDECREF(edu);
    return result;
}

/* maps_encode(handle, analysis, fields, version) -> the bytes encode_recording_index writes for the same maps,
 * or NotImplemented */
PyObject* t98py_maps_encode(PyObject* self, PyObject* args) {
    PyObject *capsule, *analysis_map, *fields, *out = NULL, *base, *value;
    Maps* m;
    long version;
    SjBuffer text = {0, 0, 0};
    char head[64];
    Py_ssize_t* positions[MAX_SHAPES];
    Py_ssize_t position;
    int first = 1, result = T98PY_CONVERTED, s;
    size_t i;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO!O!l", &capsule, &PyDict_Type, &analysis_map, &PyTuple_Type, &fields, &version) ||
        !(m = maps_of(capsule)))
        return NULL;
    if (!PyDict_CheckExact(analysis_map)) return t98py_not_implemented();
    memset(positions, 0, sizeof positions);
    for (s = 0; s < m->shape_count; ++s) {   /* where each field is in each shape (NULL: a field is missing) */
        PyObject* shape = m->shapes[s];
        Py_ssize_t f, k;
        if (!(positions[s] = (Py_ssize_t*)malloc(sizeof(Py_ssize_t) * (size_t)(PyTuple_Size(fields) + 1)))) {
            PyErr_NoMemory();
            goto cleanup;
        }
        for (f = 0; f < PyTuple_Size(fields) && positions[s]; ++f) {
            for (k = 0; k < PyTuple_Size(shape); ++k) {
                const int same = PyObject_RichCompareBool(PyTuple_GetItem(shape, k), PyTuple_GetItem(fields, f), Py_EQ);
                if (same < 0) goto cleanup;
                if (same) break;
            }
            if (k == PyTuple_Size(shape)) {
                free(positions[s]);
                positions[s] = NULL;
            } else {
                positions[s][f] = k;
            }
        }
    }
    snprintf(head, sizeof head, "{\"version\":%ld,\"records\":{", version);
    if (sj_append_raw(&text, head, strlen(head))) {
        PyErr_NoMemory();
        goto cleanup;
    }
    /* headers first, then edu-only, then analysis-only records (records.setdefault order) */
    for (i = 0; result == T98PY_CONVERTED && i < m->tables[0].count; ++i) {
        const Entry* e = &m->tables[0].entries[i];
        if (!e->key) continue;
        result = put_entry(m, &text, e, (long long)i, find(&m->tables[1], e->key, e->length, e->hash), analysis_map,
                           fields, positions, &first);
    }
    for (i = 0; result == T98PY_CONVERTED && i < m->tables[1].count; ++i) {
        const Entry* e = &m->tables[1].entries[i];
        if (!e->key || find(&m->tables[0], e->key, e->length, e->hash) >= 0) continue;
        result = put_entry(m, &text, e, -1, (long long)i, analysis_map, fields, positions, &first);
    }
    position = 0;
    while (result == T98PY_CONVERTED && PyDict_Next(analysis_map, &position, &base, &value)) {
        const char* key;
        Py_ssize_t length;
        uint32_t hash;
        if (!PyUnicode_CheckExact(base) || !key_of(base, &key, &length)) {
            result = T98PY_REFERENCE;
            break;
        }
        hash = hash_of(key, (size_t)length);
        if (find(&m->tables[0], key, (size_t)length, hash) >= 0 || find(&m->tables[1], key, (size_t)length, hash) >= 0)
            continue;
        result = t98ix_put_record(&text, base, NULL, NULL, value, fields, &first);
    }
    if (result == T98PY_CONVERTED && sj_append_raw(&text, "}}", 2)) {
        PyErr_NoMemory();
        result = T98PY_FAILED;
    }
    if (result == T98PY_CONVERTED) out = PyBytes_FromStringAndSize(text.data, (Py_ssize_t)text.length);
    else if (result == T98PY_REFERENCE) out = t98py_not_implemented();
cleanup:
    for (s = 0; s < MAX_SHAPES; ++s) free(positions[s]);
    sj_buffer_free(&text);
    return out;
}

/* maps_memory(handle) -> bytes held by the tables (keys, entries, slots, records; not the shared Python objects) */
PyObject* t98py_maps_memory(PyObject* self, PyObject* capsule) {
    Maps* m = maps_of(capsule);
    size_t total = 0, i;
    int which;
    (void)self;
    if (!m) return NULL;
    for (which = 0; which < 2; ++which) {
        const Table* t = &m->tables[which];
        total += t->capacity * (sizeof(Entry) + t->record_size) + (t->slots ? (t->mask + 1) * sizeof(uint32_t) : 0);
        for (i = 0; i < t->count; ++i)
            if (t->entries[i].key) total += t->entries[i].length;
    }
    return PyLong_FromSize_t(total);
}
