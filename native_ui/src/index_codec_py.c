/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The recording index file (data/recording_index.json, app/recording_index.py RecordingIndex) read into its
 * maps and written from them in C: one pass instead of json.load + a Python loop, and json.dumps of a
 * records dict built first. The rules are RecordingIndex._load / _save's; a document they would treat in any
 * other way (odd types, short rows, a failing summary) returns NotImplemented and Python reads it as before. */
#include "settings_store_py.h"
#include "settings_store.h"
#include "index_codec.h"
#include <string.h>

int t98ix_truthy(const SjValue* v) {   /* Python bool() of the loaded value */
    switch (v->kind) {
    case SJ_NULL: case SJ_FALSE: return 0;
    case SJ_INT: return v->big || v->integer != 0;
    case SJ_FLOAT: return v->number != 0;   /* NaN is true */
    case SJ_STRING: return v->length != 0;
    case SJ_ARRAY: case SJ_OBJECT: return v->count != 0;
    default: return 1;
    }
}

int t98ix_number(const SjValue* v, double* out) {   /* a plain int (int64) or float; not bool */
    if (v->kind == SJ_INT && !v->big) *out = (double)v->integer;
    else if (v->kind == SJ_FLOAT) *out = v->number;
    else return 0;
    return 1;
}

/* base[:8] < stale (code points; UTF-8 order is code point order) */
int t98ix_prefix_before(const char* base, size_t length, const char* stale) {
    size_t end = 0, points = 0, n = strlen(stale);
    int c;
    while (end < length && points < 8) {
        ++end;
        while (end < length && ((unsigned char)base[end] & 0xc0) == 0x80) ++end;
        ++points;
    }
    c = memcmp(base, stale, end < n ? end : n);
    return c < 0 || (c == 0 && end < n);
}

int t98ix_ends_with(const char* text, size_t length, const char* suffix) {
    const size_t n = strlen(suffix);
    return length >= n && !memcmp(text + length - n, suffix, n);
}

static PyObject* pair(const SjValue* a, const SjValue* b) {
    PyObject *x = t98py_to_python(a), *y = x ? t98py_to_python(b) : NULL, *out;
    if (!y) {
        Py_XDECREF(x);
        return NULL;
    }
    out = PyTuple_Pack(2, x, y);
    Py_DECREF(x);
    Py_DECREF(y);
    return out;
}

typedef struct {
    PyObject* fields;   /* EDU_FIELDS */
    Py_ssize_t full, v3, v4, tot, okc;
    long version;
    const char* stale;
} Rules;

/* edu_summary_from(e[2:]): the summary dict, NULL with an exception, or Py_NotImplemented (borrowed sentinel). */
static PyObject* summary_of(const SjValue* e, const Rules* rules) {
    const Py_ssize_t n = (Py_ssize_t)e->count - 2;
    PyObject* summary;
    Py_ssize_t i;
    double tot, okc;
    if (n != rules->v3 && n != rules->v4 && n != rules->full) return Py_NotImplemented;
    if (!(summary = PyDict_New())) return NULL;
    for (i = 0; i < rules->full; ++i) {
        PyObject* value;
        if (i < n) value = t98py_to_python(&e->items[2 + i]);
        else if (n == rules->v3 && i == rules->v3 + 1) value = Py_NewRef(Py_False);   /* (sec, ext, rsec) = None, False, None */
        else value = Py_NewRef(Py_None);
        if (!value || PyDict_SetItem(summary, PyTuple_GetItem(rules->fields, i), value) < 0) {
            Py_XDECREF(value);
            Py_DECREF(summary);
            return NULL;
        }
        Py_DECREF(value);
    }
    /* crc_pct = 100.0 * okc / tot if tot else None */
    {
        const SjValue* t = &e->items[2 + rules->tot];
        PyObject* crc;
        if (!t98ix_truthy(t)) {
            crc = Py_NewRef(Py_None);
        } else {
            if (!t98ix_number(t, &tot) || !t98ix_number(&e->items[2 + rules->okc], &okc)) {
                Py_DECREF(summary);
                return Py_NotImplemented;
            }
            crc = PyFloat_FromDouble(100.0 * okc / tot);
        }
        if (!crc || PyDict_SetItemString(summary, "crc_pct", crc) < 0) {
            Py_XDECREF(crc);
            Py_DECREF(summary);
            return NULL;
        }
        Py_DECREF(crc);
    }
    return summary;
}

/* One record into the maps: 0 done, 1 NotImplemented, -1 exception. */
static int load_record(const SjMember* m, PyObject* maps[3], const Rules* rules) {
    const SjValue* entry = &m->value;
    const char* base = sj_key(m);
    const SjValue *r, *e, *a;
    const SjValue one = sj_int(1);
    PyObject* key;
    int result = -1;
    if (entry->kind != SJ_OBJECT) return 1;
    r = sj_get(entry, "r", 1);
    e = sj_get(entry, "e", 1);
    a = sj_get(entry, "a", 1);
    if (r && t98ix_truthy(r) && (r->kind != SJ_ARRAY || r->count < 5)) return 1;
    if (!(key = PyUnicode_DecodeUTF8(base, (Py_ssize_t)m->key_length, "surrogatepass"))) return -1;
    if (r && t98ix_truthy(r)) {   /* ((size, mtime_ns), (freq, csm, secret)) */
        PyObject *stamp = pair(&r->items[0], &r->items[1]), *info = NULL, *value = NULL;
        PyObject* parts[3] = {NULL, NULL, NULL};
        int i, ok = stamp != NULL;
        for (i = 0; ok && i < 3; ++i) ok = (parts[i] = t98py_to_python(&r->items[2 + i])) != NULL;
        if (ok) info = PyTuple_Pack(3, parts[0], parts[1], parts[2]);
        if (info) value = PyTuple_Pack(2, stamp, info);
        ok = value && PyDict_SetItem(maps[0], key, value) >= 0;
        for (i = 0; i < 3; ++i) Py_XDECREF(parts[i]);
        Py_XDECREF(stamp);
        Py_XDECREF(info);
        Py_XDECREF(value);
        if (!ok) goto done;
    }
    if (e && t98ix_truthy(e) &&
        (rules->version == 5 || (rules->version == 4 && !t98ix_ends_with(base, m->key_length, "_ralcwi")) ||
         ((rules->version == 2 || rules->version == 3) && t98ix_prefix_before(base, m->key_length, rules->stale)))) {
        PyObject *stamp, *summary, *value = NULL;
        int ok;
        if (e->kind != SJ_ARRAY || e->count < 2) { result = 1; goto done; }
        summary = summary_of(e, rules);
        if (summary == Py_NotImplemented) { result = 1; goto done; }
        if (!summary) goto done;
        stamp = pair(&e->items[0], &e->items[1]);
        if (stamp) value = PyTuple_Pack(2, stamp, summary);
        ok = value && PyDict_SetItem(maps[1], key, value) >= 0;
        Py_XDECREF(stamp);
        Py_DECREF(summary);
        Py_XDECREF(value);
        if (!ok) goto done;
    }
    /* isinstance(a, list) and len(a) == 4 and a[3] == 1 and isinstance(a[2], dict) */
    if (a && a->kind == SJ_ARRAY && a->count == 4 && sj_equal(&a->items[3], &one) && a->items[2].kind == SJ_OBJECT) {
        PyObject* value = t98py_to_python(a);
        const int ok = value && PyDict_SetItem(maps[2], key, value) >= 0;
        Py_XDECREF(value);
        if (!ok) goto done;
    }
    result = 0;
done:
    Py_DECREF(key);
    return result;
}

/* load_recording_index(path, fields, v3_length, v4_length, version, stale_from)
 * -> (headers, edus, analysis, dirty); None when the file cannot be read (OSError: nothing loaded);
 * NotImplemented when the reference must read it. */
PyObject* t98py_load_recording_index(PyObject* self, PyObject* args) {
    PyObject *path, *fields, *maps[3] = {NULL, NULL, NULL}, *out = NULL;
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
    if (!PyArg_ParseTuple(args, "UO!nnls", &path, &PyTuple_Type, &fields, &rules.v3, &rules.v4, &current, &rules.stale))
        return NULL;
    if (current != 5) return t98py_not_implemented();   /* the migration rules below are those of version 5 */
    rules.fields = fields;
    rules.full = PyTuple_Size(fields);
    rules.tot = rules.okc = -1;
    for (i = 0; i < rules.full; ++i) {
        PyObject* name = PyTuple_GetItem(fields, i);
        if (PyUnicode_CompareWithASCIIString(name, "tot") == 0) rules.tot = i;
        if (PyUnicode_CompareWithASCIIString(name, "okc") == 0) rules.okc = i;
    }
    if (rules.tot < 0 || rules.okc < 0 || rules.tot >= rules.v3 || rules.okc >= rules.v3 || rules.v3 > rules.v4 ||
        rules.v4 > rules.full)
        return t98py_not_implemented();
    if (!(wide = t98py_wide_path(path))) return NULL;
    Py_BEGIN_ALLOW_THREADS
    error = t98s_read_file(wide, &data, &size);
    status = error ? SJ_OK : sj_parse(data, size, &root);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    free(data);
    if (error) Py_RETURN_NONE;
    if (status == SJ_NOMEM) return PyErr_NoMemory();
    if (status) return t98py_not_implemented();
    for (i = 0; i < 3; ++i)
        if (!(maps[i] = PyDict_New())) goto failed;
    if (root.kind != SJ_OBJECT) goto reference;
    version = sj_get(&root, "version", 7);
    if (version && version->kind != SJ_INT) goto reference;   /* bool / float versions: Python's == decides */
    if (!version || version->big || version->integer < 1 || version->integer > 5) {
        out = Py_BuildValue("(OOOO)", maps[0], maps[1], maps[2], Py_False);   /* not a known version: nothing */
        goto finished;
    }
    rules.version = (long)version->integer;
    records = sj_get(&root, "records", 7);
    if (records && records->kind != SJ_OBJECT) goto reference;
    for (i = 0; records && i < (Py_ssize_t)records->count; ++i) {
        const int result = load_record(&records->members[i], maps, &rules);
        if (result > 0) goto reference;
        if (result < 0) goto failed;
    }
    out = Py_BuildValue("(OOOO)", maps[0], maps[1], maps[2], rules.version != 5 ? Py_True : Py_False);
    goto finished;
reference:
    out = t98py_not_implemented();
    goto finished;
failed:
    out = NULL;
finished:
    for (i = 0; i < 3; ++i) Py_XDECREF(maps[i]);
    sj_free(&root);
    return out;
}

/* ---- writing ----------------------------------------------------------------------------------------- */
typedef struct {
    SjBuffer out;
    int first;
} Encoder;

/* One converted element (or NotImplemented: 1). */
int t98ix_put_item(SjBuffer* out, PyObject* value, int* first) {
    SjValue v;
    const int result = t98py_from_python(value, &v);
    int error;
    if (result) return result;
    error = (!*first && sj_append_raw(out, ",", 1)) || sj_append_value(out, &v, SJ_TIGHT, 0, 0);
    sj_free(&v);
    *first = 0;
    return error ? (PyErr_NoMemory(), T98PY_FAILED) : T98PY_CONVERTED;
}

/* [*a, *b]: both exact tuples or lists. */
static int put_concat(SjBuffer* out, PyObject* a, PyObject* b) {
    PyObject* parts[2] = {a, b};
    int k, first = 1, result;
    if (sj_append_raw(out, "[", 1)) return PyErr_NoMemory(), T98PY_FAILED;
    for (k = 0; k < 2; ++k) {
        PyObject* part = parts[k];
        Py_ssize_t i, n;
        if (!part) continue;
        if (!PyTuple_CheckExact(part) && !PyList_CheckExact(part)) return T98PY_REFERENCE;
        n = PyTuple_CheckExact(part) ? PyTuple_Size(part) : PyList_Size(part);
        for (i = 0; i < n; ++i)
            if ((result = t98ix_put_item(out, PyTuple_CheckExact(part) ? PyTuple_GetItem(part, i) : PyList_GetItem(part, i), &first)))
                return result;
    }
    return sj_append_raw(out, "]", 1) ? (PyErr_NoMemory(), T98PY_FAILED) : T98PY_CONVERTED;
}

/* (stamp, info) / (stamp, summary) */
static int unpack(PyObject* value, PyObject** a, PyObject** b) {
    if (!PyTuple_CheckExact(value) || PyTuple_Size(value) != 2) return 0;
    *a = PyTuple_GetItem(value, 0);
    *b = PyTuple_GetItem(value, 1);
    return 1;
}

int t98ix_put_record(SjBuffer* out, PyObject* base, PyObject* header, PyObject* edu, PyObject* analysis,
                      PyObject* fields, int* first) {
    const char* key;
    Py_ssize_t length, i;
    int result, members = 0;
    PyObject *stamp, *rest;
    if (!PyUnicode_CheckExact(base) || !(key = PyUnicode_AsUTF8AndSize(base, &length))) {
        PyErr_Clear();
        return T98PY_REFERENCE;
    }
    if ((!*first && sj_append_raw(out, ",", 1)) || sj_append_string(out, key, (size_t)length) || sj_append_raw(out, ":{", 2))
        return PyErr_NoMemory(), T98PY_FAILED;
    *first = 0;
    if (header) {
        if (!unpack(header, &stamp, &rest)) return T98PY_REFERENCE;
        if (sj_append_raw(out, "\"r\":", 4)) return PyErr_NoMemory(), T98PY_FAILED;
        if ((result = put_concat(out, stamp, rest))) return result;
        ++members;
    }
    if (edu) {   /* [*stamp, *(summary[k] for k in EDU_FIELDS)] */
        int item_first = 1;
        if (!unpack(edu, &stamp, &rest) || !PyDict_CheckExact(rest)) return T98PY_REFERENCE;
        if ((members && sj_append_raw(out, ",", 1)) || sj_append_raw(out, "\"e\":", 4)) return PyErr_NoMemory(), T98PY_FAILED;
        if ((result = put_concat(out, stamp, NULL))) return result;
        out->length -= 1;   /* reopen the list after the stamp */
        item_first = out->data[out->length - 1] == '[';
        for (i = 0; i < PyTuple_Size(fields); ++i) {
            PyObject* value = PyDict_GetItemWithError(rest, PyTuple_GetItem(fields, i));
            if (!value) {   /* KeyError (or an error): the reference raises it */
                PyErr_Clear();
                return T98PY_REFERENCE;
            }
            if ((result = t98ix_put_item(out, value, &item_first))) return result;
        }
        if (sj_append_raw(out, "]", 1)) return PyErr_NoMemory(), T98PY_FAILED;
        ++members;
    }
    if (analysis) {
        int item_first = 1;
        if ((members && sj_append_raw(out, ",", 1)) || sj_append_raw(out, "\"a\":", 4)) return PyErr_NoMemory(), T98PY_FAILED;
        if ((result = t98ix_put_item(out, analysis, &item_first))) return result;
    }
    return sj_append_raw(out, "}", 1) ? (PyErr_NoMemory(), T98PY_FAILED) : T98PY_CONVERTED;
}

/* encode_recording_index(headers, edus, analysis, fields, version) -> the UTF-8 bytes of
 * json.dumps({"version": version, "records": records}, ensure_ascii=False, separators=(",", ":")) with records
 * as RecordingIndex._save builds them, or NotImplemented. */
PyObject* t98py_encode_recording_index(PyObject* self, PyObject* args) {
    PyObject *maps[3], *fields, *base, *value, *out = NULL;
    long version;
    Py_ssize_t position;
    SjBuffer text = {0, 0, 0};
    char head[64];
    int first = 1, result = T98PY_CONVERTED, k;
    (void)self;
    if (!PyArg_ParseTuple(args, "O!O!O!O!l", &PyDict_Type, &maps[0], &PyDict_Type, &maps[1], &PyDict_Type, &maps[2],
                          &PyTuple_Type, &fields, &version))
        return NULL;
    for (k = 0; k < 3; ++k)
        if (!PyDict_CheckExact(maps[k])) return t98py_not_implemented();
    snprintf(head, sizeof head, "{\"version\":%ld,\"records\":{", version);
    if (sj_append_raw(&text, head, strlen(head))) return PyErr_NoMemory();
    /* headers first, then edu-only, then analysis-only records (records.setdefault order) */
    for (k = 0; k < 3 && result == T98PY_CONVERTED; ++k) {
        position = 0;
        while (result == T98PY_CONVERTED && PyDict_Next(maps[k], &position, &base, &value)) {
            PyObject *header = NULL, *edu = NULL, *analysis = NULL;
            if (k >= 1 && PyDict_Contains(maps[0], base)) continue;
            if (k == 2 && PyDict_Contains(maps[1], base)) continue;
            if (PyErr_Occurred()) { result = T98PY_FAILED; break; }
            header = k == 0 ? value : NULL;
            edu = k == 1 ? value : PyDict_GetItemWithError(maps[1], base);
            analysis = k == 2 ? value : PyDict_GetItemWithError(maps[2], base);
            if (PyErr_Occurred()) { result = T98PY_FAILED; break; }
            result = t98ix_put_record(&text, base, header, edu, analysis, fields, &first);
        }
    }
    if (result == T98PY_CONVERTED && sj_append_raw(&text, "}}", 2)) {
        PyErr_NoMemory();
        result = T98PY_FAILED;
    }
    if (result == T98PY_CONVERTED) out = PyBytes_FromStringAndSize(text.data, (Py_ssize_t)text.length);
    else if (result == T98PY_REFERENCE) out = t98py_not_implemented();
    sj_buffer_free(&text);
    return out;
}
