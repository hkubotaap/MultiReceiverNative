/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The display snapshot's cell records in C (app/core/ui/controller.py encode_snapshot).
 *
 * The controller encodes 126 cells ten times a second for the native window: per cell CELL ('<BBBBfHH16s') and
 * DETAIL ('<Bd256s256s256s256s') of core/ui/replay.py, the texts UTF-8 and NUL padded. encode_cells makes the same
 * bytes as those struct.pack calls after _validate_cell and _text, or answers NotImplemented for anything the
 * Python code would treat differently (other types, values outside the checks, a text too long or holding NUL,
 * a lone surrogate): the caller then runs the Python code, which raises its own errors. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <math.h>
#include <string.h>

#define CELL_SIZE (4 + 4 + 2 + 2 + 16)
#define DETAIL_SIZE (1 + 8 + 4 * 256)
#define RECORD_SIZE (CELL_SIZE + DETAIL_SIZE)
#define EXCLUDED_MODE 12

enum { OK = 0, REFERENCE = 1, FAILED = 2 };

static int not_implemented(void) { return REFERENCE; }

/* 0/1 from a bool or an int 0..255 (struct 'B'); REFERENCE for any other object */
static int byte_of(PyObject* value, unsigned char* out) {
    long n;
    if (PyBool_Check(value)) {
        *out = value == Py_True;
        return OK;
    }
    if (!PyLong_CheckExact(value)) return not_implemented();
    n = PyLong_AsLong(value);
    if (n == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return not_implemented();
    }
    if (n < 0 || n > 255) return not_implemented();
    *out = (unsigned char)n;
    return OK;
}

static int long_of(PyObject* value, long* out) {
    if (!PyLong_CheckExact(value)) return not_implemented();
    *out = PyLong_AsLong(value);
    if (*out == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return not_implemented();
    }
    return OK;
}

static int double_of(PyObject* value, double* out) {
    if (PyFloat_CheckExact(value)) {
        *out = PyFloat_AsDouble(value);
        return OK;
    }
    if (PyLong_CheckExact(value)) {
        *out = PyLong_AsDouble(value);
        if (*out == -1.0 && PyErr_Occurred()) {
            PyErr_Clear();
            return not_implemented();
        }
        return OK;
    }
    return not_implemented();
}

/* _text(value, size): UTF-8, shorter than size, no NUL, padded with NUL */
static int text_into(PyObject* value, unsigned char* out, Py_ssize_t size) {
    const char* data;
    Py_ssize_t length;
    if (!PyUnicode_Check(value)) return not_implemented();
    if (!(data = PyUnicode_AsUTF8AndSize(value, &length))) {
        PyErr_Clear();
        return not_implemented();
    }
    if (length >= size || memchr(data, 0, (size_t)length)) return not_implemented();
    memcpy(out, data, (size_t)length);
    memset(out + length, 0, (size_t)(size - length));
    return OK;
}

static int attribute(PyObject* object, const char* name, PyObject** out) {
    *out = PyObject_GetAttrString(object, name);
    if (!*out) {
        PyErr_Clear();
        return not_implemented();
    }
    return OK;
}

static void put_u16(unsigned char* at, long v) {
    at[0] = (unsigned char)(v & 0xff);
    at[1] = (unsigned char)((v >> 8) & 0xff);
}

/* little-endian IEEE: x86-64 stores so already */
static void put_float(unsigned char* at, float v) { memcpy(at, &v, 4); }
static void put_double(unsigned char* at, double v) { memcpy(at, &v, 8); }

static int encode_cell(PyObject* cell, unsigned char* out) {
    static const char* const flags[] = {"receiving", "playing", "mode", "encrypted"};
    static const char* const texts[] = {"protocol", "audio", "secret", "sacch"};
    PyObject *value = NULL, *details = NULL;
    double crc, age = 0.0;
    long user, maker;
    int i, rc;
    unsigned char mode = 0;
    for (i = 0; i < 4; ++i) {
        if ((rc = attribute(cell, flags[i], &value)) != OK) return rc;
        rc = byte_of(value, &out[i]);
        Py_DECREF(value);
        if (rc != OK) return rc;
    }
    mode = out[2];
    if (mode > EXCLUDED_MODE) return not_implemented();
    if ((rc = attribute(cell, "crc", &value)) != OK) return rc;
    rc = double_of(value, &crc);
    Py_DECREF(value);
    if (rc != OK) return rc;
    if (!isfinite(crc) || !(crc == -1 || (crc >= 0 && crc <= 100))) return not_implemented();
    put_float(out + 4, (float)crc);
    if ((rc = attribute(cell, "user", &value)) != OK) return rc;
    rc = long_of(value, &user);
    Py_DECREF(value);
    if (rc != OK || user < 0 || user > 65535) return rc != OK ? rc : not_implemented();
    if ((rc = attribute(cell, "maker", &value)) != OK) return rc;
    rc = long_of(value, &maker);
    Py_DECREF(value);
    if (rc != OK || maker < 0 || maker > 65535) return rc != OK ? rc : not_implemented();
    put_u16(out + 8, user);
    put_u16(out + 10, maker);
    if ((rc = attribute(cell, "csm", &value)) != OK) return rc;
    rc = text_into(value, out + 12, 16);
    Py_DECREF(value);
    if (rc != OK) return rc;
    out += CELL_SIZE;
    if ((rc = attribute(cell, "details", &details)) != OK) return rc;
    if (details == Py_None) {
        out[0] = 0;
        put_double(out + 1, 0.0);
        memset(out + 9, 0, 4 * 256);
        Py_DECREF(details);
        return OK;
    }
    if ((rc = attribute(details, "age", &value)) == OK) {
        rc = double_of(value, &age);
        Py_DECREF(value);
    }
    if (rc == OK && (!isfinite(age) || age < 0)) rc = not_implemented();
    for (i = 0; rc == OK && i < 4; ++i) {
        if ((rc = attribute(details, texts[i], &value)) != OK) break;
        rc = text_into(value, out + 9 + 256 * i, 256);
        Py_DECREF(value);
    }
    if (rc == OK) {
        /* struct packs d.age if d else 0.0 and d is not None: a falsy details object differs */
        int truth = PyObject_IsTrue(details);
        if (truth < 0) {
            PyErr_Clear();
            rc = not_implemented();
        } else if (!truth) {
            rc = not_implemented();
        } else {
            out[0] = 1;
            put_double(out + 1, age);
        }
    }
    Py_DECREF(details);
    return rc;
}

/* encode_cells(cells) -> bytes of every cell's CELL and DETAIL records, or NotImplemented */
static PyObject* encode_cells(PyObject* self, PyObject* cells) {
    PyObject *sequence, *out;
    Py_ssize_t n, i;
    unsigned char* data;
    (void)self;
    if (!(sequence = PySequence_Tuple(cells))) return NULL;
    n = PyTuple_Size(sequence);
    if (!(data = (unsigned char*)PyMem_Malloc((size_t)(n ? n : 1) * RECORD_SIZE))) {
        Py_DECREF(sequence);
        return PyErr_NoMemory();
    }
    for (i = 0; i < n; ++i) {
        const int rc = encode_cell(PyTuple_GetItem(sequence, i), data + (size_t)i * RECORD_SIZE);
        if (rc != OK) {
            PyMem_Free(data);
            Py_DECREF(sequence);
            if (rc == FAILED) return NULL;
            Py_RETURN_NOTIMPLEMENTED;
        }
    }
    out = PyBytes_FromStringAndSize((const char*)data, n * RECORD_SIZE);
    PyMem_Free(data);
    Py_DECREF(sequence);
    return out;
}

static PyObject* abi(PyObject* self, PyObject* unused) {
    (void)self;
    (void)unused;
    return PyLong_FromLong(1);
}

static PyMethodDef methods[] = {
    {"abi", abi, METH_NOARGS, "Interface version."},
    {"encode_cells", encode_cells, METH_O, "The snapshot's CELL + DETAIL records of every cell, or NotImplemented."},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_display_codec", NULL, -1, methods};

PyMODINIT_FUNC PyInit__display_codec(void) { return PyModule_Create(&module); }
