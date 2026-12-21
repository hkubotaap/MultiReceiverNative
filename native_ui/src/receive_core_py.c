/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* _receive_core: the receive path's per-frame work in C (package 5), as a CPython stable-ABI module.
 *
 * First piece: the voice FEC report of core.audio.ambe_adapter.fec_demod_with_errors. The Golay / parity /
 * PN de-FEC itself is the codec's own ambe2_fec (vendor/c/ambe2.c, FEC-HARD-P23-v1), called through the
 * address of the function in the decoder DLL the AMBE+2 decoder already uses, so both see the same code.
 * This module only adds the INFO49 -> T49 (ThumbDV) bit order and builds the FecResult, which Python did with
 * per-bit lists for every 9-byte block. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdint.h>
#include <string.h>

typedef int (*FecFunction)(const uint8_t* data, int len, int format, uint32_t u[4], int* e0, int* e1, int* failure);

static FecFunction fec;
static int dibit_format;
static unsigned char t49_q[49];
static PyObject* result_type;   /* FecResult(payload, c0_errors, total_errors) */

/* fec_setup(address, dibit36_format, t49_q, result_type): bind the decoder DLL's ambe2_fec */
static PyObject* fec_setup(PyObject* self, PyObject* args) {
    unsigned long long address;
    int format;
    PyObject *order, *type;
    Py_ssize_t i;
    (void)self;
    if (!PyArg_ParseTuple(args, "KiOO", &address, &format, &order, &type)) return NULL;
    if (!address || !PySequence_Check(order) || PySequence_Size(order) != 49 || !PyCallable_Check(type)) {
        PyErr_SetString(PyExc_ValueError, "Invalid FEC setup");
        return NULL;
    }
    for (i = 0; i < 49; ++i) {
        PyObject* item = PySequence_GetItem(order, i);
        const long value = item ? PyLong_AsLong(item) : -1;
        Py_XDECREF(item);
        if (value < 0 || value > 48) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid T49 order");
            return NULL;
        }
        t49_q[i] = (unsigned char)value;
    }
    Py_XDECREF(result_type);
    result_type = Py_NewRef(type);
    dibit_format = format;
    fec = (FecFunction)(uintptr_t)address;
    Py_RETURN_NONE;
}

/* u0..u3 (12, 12, 11, 14 bits) -> INFO49 bit p[k] -> T49 bytes with t[j] = p[Q[j]] (MSB first, 7 pad bits 0) */
static void t49_bytes(const uint32_t u[4], unsigned char out[7]) {
    static const int widths[4] = {12, 12, 11, 14};
    unsigned char p[49];
    int word, k, at = 0, j;
    for (word = 0; word < 4; ++word)
        for (k = widths[word] - 1; k >= 0; --k) p[at++] = (unsigned char)((u[word] >> k) & 1);
    memset(out, 0, 7);
    for (j = 0; j < 49; ++j)
        if (p[t49_q[j]]) out[j >> 3] |= (unsigned char)(0x80 >> (j & 7));
}

/* One report, or NULL with an exception, or Py_NotImplemented (borrowed) for input the reference handles. */
static PyObject* report(PyObject* payload) {
    char* data;
    Py_ssize_t length;
    uint32_t u[4];
    int e0 = 0, e1 = 0, failure = 0;
    unsigned char out[7];
    PyObject *bytes, *result;
    if (PyBytes_CheckExact(payload)) {
        data = PyBytes_AsString(payload);
        length = PyBytes_Size(payload);
    } else if (PyByteArray_CheckExact(payload)) {
        data = PyByteArray_AsString(payload);
        length = PyByteArray_Size(payload);
    } else {
        return Py_NotImplemented;
    }
    if (length != 9 || fec((const uint8_t*)data, 9, dibit_format, u, &e0, &e1, &failure) != 0) return Py_NotImplemented;
    t49_bytes(u, out);
    if (!(bytes = PyBytes_FromStringAndSize((const char*)out, 7))) return NULL;
    result = PyObject_CallFunction(result_type, "Oii", bytes, e0, e0 + e1);
    Py_DECREF(bytes);
    return result;
}

/* fec_report(payload) -> FecResult, or NotImplemented (not bound, not 9 bytes of bytes/bytearray) */
static PyObject* fec_report(PyObject* self, PyObject* payload) {
    PyObject* result;
    (void)self;
    if (!fec) Py_RETURN_NOTIMPLEMENTED;
    result = report(payload);
    if (result == Py_NotImplemented) Py_RETURN_NOTIMPLEMENTED;
    return result;
}

/* fec_reports(payloads) -> [FecResult, ...], or NotImplemented if any one is left to the reference */
static PyObject* fec_reports(PyObject* self, PyObject* payloads) {
    PyObject *out, *item, *result;
    Py_ssize_t i, n;
    (void)self;
    if (!fec || !PyList_CheckExact(payloads)) Py_RETURN_NOTIMPLEMENTED;
    n = PyList_Size(payloads);
    if (!(out = PyList_New(n))) return NULL;
    for (i = 0; i < n; ++i) {
        item = PyList_GetItem(payloads, i);
        result = report(item);
        if (result == Py_NotImplemented) {
            Py_DECREF(out);
            Py_RETURN_NOTIMPLEMENTED;
        }
        if (!result) {
            Py_DECREF(out);
            return NULL;
        }
        PyList_SetItem(out, i, result);
    }
    return out;
}

/* ---- soft FEC quality (IndependentAmbe.soft_quality_bad) -------------------------------------------- */
static unsigned char interleave[72][2];   /* bit 2*s + k of the DIBIT36 block -> (word, bit) of c */
static int interleave_ready;

/* soft_setup(cells): the S28 Annex H de-interleave as 72 (word, bit) pairs (bitio T.INTERLEAVE flattened) */
static PyObject* soft_setup(PyObject* self, PyObject* cells) {
    Py_ssize_t i;
    (void)self;
    if (!PySequence_Check(cells) || PySequence_Size(cells) != 72) {
        PyErr_SetString(PyExc_ValueError, "Invalid interleave table");
        return NULL;
    }
    for (i = 0; i < 72; ++i) {
        PyObject* pair = PySequence_GetItem(cells, i);
        long word = -1, bit = -1;
        if (pair && PySequence_Check(pair) && PySequence_Size(pair) == 2) {
            PyObject *a = PySequence_GetItem(pair, 0), *b = PySequence_GetItem(pair, 1);
            word = a ? PyLong_AsLong(a) : -1;
            bit = b ? PyLong_AsLong(b) : -1;
            Py_XDECREF(a);
            Py_XDECREF(b);
        }
        Py_XDECREF(pair);
        if (word < 0 || word > 3 || bit < 0 || bit > 23) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid interleave table");
            return NULL;
        }
        interleave[i][0] = (unsigned char)word;
        interleave[i][1] = (unsigned char)bit;
    }
    interleave_ready = 1;
    Py_RETURN_NONE;
}

/* bitio.dibit36_to_c */
static void dibit36_to_c(const unsigned char* data, uint32_t c[4]) {
    int i;
    c[0] = c[1] = c[2] = c[3] = 0;
    for (i = 0; i < 72; ++i)
        c[interleave[i][0]] |= (uint32_t)((data[i >> 3] >> (7 - (i & 7))) & 1) << interleave[i][1];
}

static int popcount(uint32_t v) {
    int n = 0;
    while (v) v &= v - 1, ++n;
    return n;
}

static const unsigned char* nine_bytes(PyObject* value) {
    if (PyBytes_CheckExact(value) && PyBytes_Size(value) == 9) return (const unsigned char*)PyBytes_AsString(value);
    if (PyByteArray_CheckExact(value) && PyByteArray_Size(value) == 9) return (const unsigned char*)PyByteArray_AsString(value);
    return NULL;
}

/* soft_quality_bad(raw, soft) -> True / False, None when soft is not a valid codeword of this frame
 * (bitio.soft_fec_decode raised InputInvalid), or NotImplemented for input the reference handles. */
static PyObject* soft_quality_bad(PyObject* self, PyObject* args) {
    PyObject *raw_object, *soft_object;
    const unsigned char *raw, *soft;
    uint32_t hard[4], code[4], u[4];
    int e0 = 0, e1 = 0, failure = 0, d0, d1;
    (void)self;
    if (!PyArg_ParseTuple(args, "OO", &raw_object, &soft_object)) return NULL;
    if (!fec || !interleave_ready || !(raw = nine_bytes(raw_object)) || !(soft = nine_bytes(soft_object)))
        Py_RETURN_NOTIMPLEMENTED;
    dibit36_to_c(raw, hard);
    dibit36_to_c(soft, code);
    /* soft_fec_decode: the soft word must decode without errors and carry the same unprotected c2 / c3 */
    if (fec(soft, 9, dibit_format, u, &e0, &e1, &failure) != 0 || e0 || e1 || code[2] != hard[2] || code[3] != hard[3])
        Py_RETURN_NONE;
    d0 = popcount(hard[0] ^ code[0]);
    d1 = popcount(hard[1] ^ code[1]);
    e0 = d0 < 4 ? d0 : 4;
    e1 = d1 < 3 ? d1 : 3;
    return PyBool_FromLong(e0 == 4 || e0 >= 4 || (e0 >= 2 && e0 + e1 >= 6));
}

static PyObject* abi(PyObject* self, PyObject* unused) {
    (void)self;
    (void)unused;
    return PyLong_FromLong(1);
}

PyObject* t98py_playback_setup(PyObject*, PyObject*);   /* playback_core_py.c */
PyObject* t98py_playback_new(PyObject*, PyObject*);
PyObject* t98py_playback_decode(PyObject*, PyObject*);
PyObject* t98py_playback_conceal(PyObject*, PyObject*);
PyObject* t98py_playback_state(PyObject*, PyObject*);
PyObject* t98py_playback_set_secret(PyObject*, PyObject*);
PyObject* t98py_playback_agc(PyObject*, PyObject*);
PyObject* t98py_playback_agc_new_segment(PyObject*, PyObject*);
PyObject* t98py_playback_reception(PyObject*, PyObject*);
PyObject* t98py_playback_handoff(PyObject*, PyObject*);
PyObject* t98py_playback_concealment(PyObject*, PyObject*);
PyObject* t98py_playback_codec_state(PyObject*, PyObject*);
PyObject* t98py_playback_close_codec(PyObject*, PyObject*);
PyObject* t98py_playback_packet_setup(PyObject*, PyObject*);
PyObject* t98py_playback_packet_values(PyObject*, PyObject*);
PyObject* t98py_playback_decode_packet(PyObject*, PyObject*);
PyObject* t98py_playback_meta(PyObject*, PyObject*);
PyObject* t98py_playback_frame_api(PyObject*, PyObject*);

static PyMethodDef methods[] = {
    {"playback_setup", t98py_playback_setup, METH_VARARGS, "Bind the codec, BLAS and tables for native playback."},
    {"playback_new", t98py_playback_new, METH_VARARGS, "A native AMBE+2 playback stream."},
    {"playback_agc", t98py_playback_agc, METH_O, "SpeechAgc (gain, env, fast_left)."},
    {"playback_agc_new_segment", t98py_playback_agc_new_segment, METH_O, "SpeechAgc.new_segment."},
    {"playback_reception", t98py_playback_reception, METH_O, "Reception counters (State bytes, rates)."},
    {"playback_handoff", t98py_playback_handoff, METH_O, "The call state a VoicePlayback continues from."},
    {"playback_concealment", t98py_playback_concealment, METH_O, "Concealment state for a hand-off."},
    {"playback_codec_state", t98py_playback_codec_state, METH_O, "Codec state bytes and shelf, or None."},
    {"playback_close_codec", t98py_playback_close_codec, METH_O, "VoicePlayback.close: drop the codec only."},
    {"playback_packet_setup", t98py_playback_packet_setup, METH_VARARGS, "Bind the packet constants."},
    {"playback_packet_values", t98py_playback_packet_values, METH_O, "native_playback.packet_values in C."},
    {"playback_decode_packet", t98py_playback_decode_packet, METH_VARARGS, "NativePlayback.decode of a packet."},
    {"playback_meta", t98py_playback_meta, METH_O, "(crc window, csm, updated, revision)."},
    {"playback_frame_api", t98py_playback_frame_api, METH_NOARGS, "Per-frame entry capsule for native modules."},
    {"playback_decode", t98py_playback_decode, METH_VARARGS, "VoicePlayback.decode of one burst."},
    {"playback_conceal", t98py_playback_conceal, METH_VARARGS, "VoicePlayback.conceal_missing."},
    {"playback_state", t98py_playback_state, METH_O, "(secret, last_reason, recording_actions)."},
    {"playback_set_secret", t98py_playback_set_secret, METH_VARARGS, "Set the call's secret state."},
    {"fec_setup", fec_setup, METH_VARARGS, "Bind the decoder DLL's ambe2_fec and the T49 order."},
    {"fec_report", fec_report, METH_O, "fec_demod_with_errors(payload) in C, or NotImplemented."},
    {"fec_reports", fec_reports, METH_O, "[fec_demod_with_errors(p) for p in payloads] in C, or NotImplemented."},
    {"soft_setup", soft_setup, METH_O, "Bind the DIBIT36 de-interleave table."},
    {"soft_quality_bad", soft_quality_bad, METH_VARARGS, "IndependentAmbe.soft_quality_bad in C, or NotImplemented."},
    {"abi", abi, METH_NOARGS, "Receive core ABI version."},
    {NULL, NULL, 0, NULL}};

static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_receive_core", NULL, -1, methods, NULL, NULL, NULL, NULL};

PyMODINIT_FUNC PyInit__receive_core(void) { return PyModule_Create(&module); }
