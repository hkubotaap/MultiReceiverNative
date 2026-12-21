/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* _receive_core playback functions: the bridge to playback_core.c (core.audio.native_playback.NativePlayback).
 * Python extracts each packet's values with Python's own rules and passes plain numbers here. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <string.h>
#include <limits.h>
#include "playback_core.h"
#include "playback_frame_api.h"
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <time.h>
#endif

#define CAPSULE "t98.playback"

/* Py_SETREF / Py_XSETREF are not in the limited API */
static void set_ref(PyObject** slot, PyObject* value) {
    PyObject* old = *slot;
    *slot = value;
    Py_XDECREF(old);
}

/* One call: the C playback state and what NativePlayback keeps beside it (VoicePlayback.crc_window and
 * ReceptionQuality's csm / updated / revision, updated after every decode). */
typedef struct {
    T98Playback* p;
    PyObject* csm;                 /* str */
    double updated;                /* time.monotonic() of the last decode, 0 = never */
    unsigned long long revision;
    unsigned char crc[25];
    unsigned crc_head, crc_count;
} Bridge;

/* Packet constants (playback_packet_setup): VoiceBurstPacket, VOICE_FORMAT_RAW_3600, AMBE2, VOICE_CONTROL_MSG_TYPES */
static PyObject *packet_type, *raw_3600, *ambe2_codec, *control_types;

static T98PlaybackCodec codec;
static int codec_ready;
static PyObject* numeric_invalid;   /* ambe2 NumericInvalid */

static int sequence_values(PyObject* sequence, Py_ssize_t count, double* out, long long* integers) {
    Py_ssize_t i;
    if (!PySequence_Check(sequence) || PySequence_Size(sequence) != count) return 0;
    for (i = 0; i < count; ++i) {
        PyObject* item = PySequence_GetItem(sequence, i);
        if (!item) return 0;
        if (out) out[i] = PyFloat_AsDouble(item);
        if (integers) integers[i] = PyLong_AsLongLong(item);
        Py_DECREF(item);
        if (PyErr_Occurred()) return 0;
    }
    return 1;
}

/* playback_setup(addresses, state_size, meta_size, dibit_format, shelf_gains, dot, dot_bits, interleave, t49_q,
 *                decay_gains, numeric_invalid, max_filled)
 * addresses: create_shelf, destroy, decode, decode_soft, decode_missing, fec, get_state, set_state */
PyObject* t98py_playback_setup(PyObject* self, PyObject* args) {
    PyObject *addresses, *gains, *interleave, *order, *decay, *numeric;
    unsigned long long dot;
    int state_size, meta_size, dibit, dot_bits;
    long long max_filled;
    long long values[144], function[8];
    double shelf[2], decay_values[6];
    T98PlaybackCodec c;
    int i;
    (void)self;
    if (!PyArg_ParseTuple(args, "OiiiOKiOOOOL", &addresses, &state_size, &meta_size, &dibit, &gains, &dot, &dot_bits,
                          &interleave, &order, &decay, &numeric, &max_filled))
        return NULL;
    memset(&c, 0, sizeof c);
    if (!sequence_values(addresses, 8, NULL, function) || !sequence_values(gains, 2, shelf, NULL) ||
        !sequence_values(interleave, 144, NULL, values) || !sequence_values(decay, 6, decay_values, NULL)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid playback setup");
        return NULL;
    }
    for (i = 0; i < 8; ++i)
        if (!function[i]) {
            PyErr_SetString(PyExc_ValueError, "Missing codec entry point");
            return NULL;
        }
    c.create_shelf = (void* (*)(double))(uintptr_t)function[0];
    c.destroy = (void (*)(void*))(uintptr_t)function[1];
    c.decode = (int (*)(void*, const uint8_t*, int, int, int, int, int, int, int16_t*, double*, void*))(uintptr_t)function[2];
    c.decode_soft = (int (*)(void*, const uint8_t*, const uint8_t*, int, int, int16_t*, double*, void*))(uintptr_t)function[3];
    c.decode_missing = (int (*)(void*, int16_t*, double*, void*))(uintptr_t)function[4];
    c.fec = (int (*)(const uint8_t*, int, int, uint32_t*, int*, int*, int*))(uintptr_t)function[5];
    c.get_state = (void (*)(const void*, void*))(uintptr_t)function[6];
    c.set_state = (void (*)(void*, const void*))(uintptr_t)function[7];
    c.state_size = state_size;
    c.meta_size = meta_size;
    c.dibit_format = dibit;
    c.shelf_gain[0] = shelf[0];
    c.shelf_gain[1] = shelf[1];
    c.dot = (void*)(uintptr_t)dot;
    c.dot_bits = (unsigned)dot_bits;
    for (i = 0; i < 72; ++i) {
        if (values[2 * i] < 0 || values[2 * i] > 3 || values[2 * i + 1] < 0 || values[2 * i + 1] > 23) {
            PyErr_SetString(PyExc_ValueError, "Invalid interleave table");
            return NULL;
        }
        c.interleave[i][0] = (unsigned char)values[2 * i];
        c.interleave[i][1] = (unsigned char)values[2 * i + 1];
    }
    if (!sequence_values(order, 49, NULL, values)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid T49 order");
        return NULL;
    }
    for (i = 0; i < 49; ++i) c.t49_q[i] = (unsigned char)values[i];
    memcpy(c.decay_gains, decay_values, sizeof decay_values);
    c.max_filled = max_filled;
    if (state_size <= 0 || meta_size <= 0 || !dot || max_filled < 0) {
        PyErr_SetString(PyExc_ValueError, "Invalid playback setup");
        return NULL;
    }
    codec = c;
    Py_XDECREF(numeric_invalid);
    numeric_invalid = Py_NewRef(numeric);
    codec_ready = 1;
    Py_RETURN_NONE;
}

static void destroy(PyObject* capsule) {
    Bridge* b = (Bridge*)PyCapsule_GetPointer(capsule, CAPSULE);
    if (!b) return;
    t98pb_destroy(b->p);
    Py_XDECREF(b->csm);
    free(b);
}

static Bridge* bridge_of(PyObject* capsule) { return (Bridge*)PyCapsule_GetPointer(capsule, CAPSULE); }

static T98Playback* playback_of(PyObject* capsule) {
    Bridge* b = bridge_of(capsule);
    return b ? b->p : NULL;
}

static double monotonic(void) {   /* time.monotonic(): QueryPerformanceCounter on Windows */
#ifdef _WIN32
    LARGE_INTEGER counter, frequency;
    QueryPerformanceCounter(&counter);
    QueryPerformanceFrequency(&frequency);
    return (double)counter.QuadPart / (double)frequency.QuadPart;
#else
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (double)now.tv_sec + now.tv_nsec * 1e-9;
#endif
}

/* After a decode: crc_window.append(bool(crc)); reception: csm = str(csm or csm), updated, revision += 1. */
static int bookkeeping(Bridge* b, int crc, PyObject* csm) {
    int truth = csm ? PyObject_IsTrue(csm) : 0;
    if (truth < 0) return 0;
    if (truth) {
        PyObject* text = PyObject_Str(csm);
        if (!text) return 0;
        set_ref(&b->csm, text);
    }
    b->crc[(b->crc_head + b->crc_count) % 25] = (unsigned char)!!crc;
    if (b->crc_count < 25) ++b->crc_count;
    else b->crc_head = (b->crc_head + 1) % 25;
    b->updated = monotonic();
    ++b->revision;
    return 1;
}

/* playback_new(agc_gain) -> handle */
PyObject* t98py_playback_new(PyObject* self, PyObject* args) {
    double gain;
    T98Playback* p;
    (void)self;
    if (!PyArg_ParseTuple(args, "d", &gain)) return NULL;
    if (!codec_ready) {
        PyErr_SetString(PyExc_RuntimeError, "Playback codec not bound");
        return NULL;
    }
    {
        Bridge* b = (Bridge*)calloc(1, sizeof(Bridge));
        PyObject* capsule;
        if (!b) return PyErr_NoMemory();
        if (!(b->csm = PyUnicode_FromString(""))) {
            free(b);
            return NULL;
        }
        if (!(p = t98pb_create(&codec, gain))) {
            Py_DECREF(b->csm);
            free(b);
            return PyErr_NoMemory();
        }
        b->p = p;
        if (!(capsule = PyCapsule_New(b, CAPSULE, destroy))) {
            t98pb_destroy(p);
            Py_DECREF(b->csm);
            free(b);
        }
        return capsule;
    }
}

static int options_of(PyObject* tuple, T98PlaybackOptions* o) {
    PyObject* agc;
    memset(o, 0, sizeof *o);
    if (!PyArg_ParseTuple(tuple, "ppppppppdO", &o->listening, &o->rich_as_voice, &o->soft_voice_fec,
                          &o->noise_suppression, &o->crc_concealment, &o->pitch_plc, &o->speaker_agc, &o->shelf,
                          &o->quality_minimum, &agc))
        return 0;
    if (!sequence_values(agc, 7, o->agc, NULL)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid AGC coefficients");
        return 0;
    }
    o->agc_set = 1;
    return 1;
}

static PyObject* failure(int code) {
    switch (code) {
    case T98PB_NOMEM: return PyErr_NoMemory();
    case T98PB_NUMERIC: PyErr_SetString(numeric_invalid, "NUMERIC_INVALID (C port)"); return NULL;
    case T98PB_KEY: PyErr_SetString(PyExc_ValueError, "Invalid secret key"); return NULL;
    case T98PB_CODEC:
        PyErr_SetString(PyExc_RuntimeError, "Native frame decode failed (state must not be retried)");
        return NULL;
    default: PyErr_SetString(PyExc_ValueError, "Invalid native playback input"); return NULL;
    }
}

static PyObject* decoded(Bridge* b, const T98PlaybackPacket* q, const T98PlaybackOptions* o, PyObject* csm);

/* playback_decode(handle, payload, call_stat, crc, parity, mode, msg_trusted, missed_known, missed, pending_missed,
 *                 soft, soft_totals, key, options, csm) -> (pcm bytearray, [payload, ...] or None) */
PyObject* t98py_playback_decode(PyObject* self, PyObject* args) {
    PyObject *capsule, *payload, *soft, *totals, *options, *csm;
    Bridge* b;
    T98PlaybackPacket q;
    T98PlaybackOptions o;
    unsigned long long missed;
    long long pending, key;
    int i;
    (void)self;
    memset(&q, 0, sizeof q);
    if (!PyArg_ParseTuple(args, "OSippippKLOOLOO", &capsule, &payload, &q.call_stat, &q.crc, &q.parity, &q.mode,
                          &q.msg_trusted, &q.missed_known, &missed, &pending, &soft, &totals, &key, &options, &csm))
        return NULL;
    if (!(b = bridge_of(capsule)) || !options_of(options, &o)) return NULL;
    if (PyBytes_Size(payload) != 36) {
        PyErr_SetString(PyExc_ValueError, "Expected one 36-byte burst");
        return NULL;
    }
    q.payload = (const uint8_t*)PyBytes_AsString(payload);
    q.missed = missed;
    q.pending_missed = pending;
    q.key = key;
    if (soft != Py_None) {
        long long values[4];
        if (!PyBytes_Check(soft) || PyBytes_Size(soft) != 36 || !sequence_values(totals, 4, NULL, values)) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid soft codewords");
            return NULL;
        }
        q.soft = (const uint8_t*)PyBytes_AsString(soft);
        for (i = 0; i < 4; ++i) q.soft_totals[i] = values[i];
    }
    return decoded(b, &q, &o, csm == Py_None ? NULL : csm);
}

/* decode + bookkeeping -> (pcm bytearray, [payload, ...] or None) */
static PyObject* decoded(Bridge* b, const T98PlaybackPacket* q, const T98PlaybackOptions* o, PyObject* csm) {
    PyObject *pcm, *list;
    uint8_t payloads[4][7];
    int has_payloads, result, i;
    if (!(pcm = PyByteArray_FromStringAndSize(NULL, 640 * sizeof(int16_t)))) return NULL;
    result = t98pb_decode(b->p, q, o, (int16_t*)PyByteArray_AsString(pcm), payloads, &has_payloads);
    if (result) {
        Py_DECREF(pcm);
        return failure(result);
    }
    if (!bookkeeping(b, q->crc, csm)) {
        Py_DECREF(pcm);
        return NULL;
    }
    if (!has_payloads) return Py_BuildValue("(NO)", pcm, Py_None);
    if (!(list = PyList_New(4))) {
        Py_DECREF(pcm);
        return NULL;
    }
    for (i = 0; i < 4; ++i) PyList_SetItem(list, i, PyBytes_FromStringAndSize((const char*)payloads[i], 7));
    return Py_BuildValue("(NN)", pcm, list);
}

/* playback_conceal(handle, frames, options) -> pcm bytearray */
PyObject* t98py_playback_conceal(PyObject* self, PyObject* args) {
    PyObject *capsule, *options, *out;
    T98Playback* p;
    T98PlaybackOptions o;
    long long frames;
    int16_t* pcm = NULL;
    size_t count = 0;
    int result;
    (void)self;
    if (!PyArg_ParseTuple(args, "OLO", &capsule, &frames, &options)) return NULL;
    if (!(p = playback_of(capsule)) || !options_of(options, &o)) return NULL;
    if ((result = t98pb_conceal(p, frames, &o, &pcm, &count))) return failure(result);
    out = PyByteArray_FromStringAndSize((const char*)pcm, (Py_ssize_t)(count * sizeof(int16_t)));
    free(pcm);
    return out;
}

/* playback_state(handle) -> (secret -1/0/1, last_reason, [actions]) */
PyObject* t98py_playback_state(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    const char* actions[4];
    PyObject* list;
    int i, n;
    (void)self;
    if (!p) return NULL;
    n = t98pb_actions(p, actions);
    if (!(list = PyList_New(n))) return NULL;
    for (i = 0; i < n; ++i) PyList_SetItem(list, i, PyUnicode_FromString(actions[i]));
    return Py_BuildValue("(isN)", t98pb_secret(p), t98pb_last_reason(p), list);
}

/* playback_agc(handle) -> (gain, env, fast_left) */
PyObject* t98py_playback_agc(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    double agc[3];
    (void)self;
    if (!p) return NULL;
    t98pb_agc(p, agc);
    return Py_BuildValue("(ddL)", agc[0], agc[1], (long long)agc[2]);
}

/* playback_agc_new_segment(handle) */
PyObject* t98py_playback_agc_new_segment(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    (void)self;
    if (!p) return NULL;
    t98pb_agc_new_segment(p);
    Py_RETURN_NONE;
}

/* playback_reception(handle) -> (state bytes, full rate, short rate) */
PyObject* t98py_playback_reception(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    unsigned char state[1024];
    double rates[2];
    size_t size;
    (void)self;
    if (!p) return NULL;
    size = t98pb_reception(p, state, sizeof state, rates);
    if (size > sizeof state) {
        PyErr_SetString(PyExc_RuntimeError, "Reception state too large");
        return NULL;
    }
    return Py_BuildValue("(y#dd)", (const char*)state, (Py_ssize_t)size, rates[0], rates[1]);
}

/* playback_handoff(handle) -> (secret, data_run, in_data, key_mismatch, analysis_key or None, conceal_run,
 *                              [(rms, zcr), ...], quality_low, quality_target, quality_gain) */
PyObject* t98py_playback_handoff(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    T98PlaybackHandoff h;
    PyObject *rows, *key;
    unsigned r;
    (void)self;
    if (!p) return NULL;
    t98pb_handoff(p, &h);
    if (!(rows = PyList_New(h.voice_count))) return NULL;
    for (r = 0; r < h.voice_count; ++r) {
        PyObject* row = Py_BuildValue("(dd)", h.voice_quality[r][0], h.voice_quality[r][1]);
        if (!row) {
            Py_DECREF(rows);
            return NULL;
        }
        PyList_SetItem(rows, r, row);
    }
    key = h.has_analysis_key ? PyLong_FromLongLong(h.analysis_key) : Py_NewRef(Py_None);
    if (!key) {
        Py_DECREF(rows);
        return NULL;
    }
    return Py_BuildValue("(iLiiNLNidd)", h.secret, (long long)h.data_run, h.in_data, h.key_mismatch, key,
                         (long long)h.conceal_run, rows, h.quality_low, h.quality_target, h.quality_gain);
}

/* playback_concealment(handle) -> (last_good int16 bytes or None, history float64 bytes, lost, position, periods,
 *                                  period or None, prefed, lost_pcm int16 bytes or None) */
PyObject* t98py_playback_concealment(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    T98PlaybackConcealment c;
    PyObject *good, *lost, *period;
    (void)self;
    if (!p) return NULL;
    t98pb_concealment(p, &c);
    good = c.last_good ? PyBytes_FromStringAndSize((const char*)c.last_good, 160 * sizeof(int16_t)) : Py_NewRef(Py_None);
    lost = c.lost_pcm ? PyBytes_FromStringAndSize((const char*)c.lost_pcm, (Py_ssize_t)(c.lost_count * sizeof(int16_t)))
                      : Py_NewRef(Py_None);
    period = c.period ? PyLong_FromUnsignedLongLong(c.period) : Py_NewRef(Py_None);
    if (!good || !lost || !period) {
        Py_XDECREF(good);
        Py_XDECREF(lost);
        Py_XDECREF(period);
        return NULL;
    }
    return Py_BuildValue("(Ny#KKKNLN)", good, (const char*)c.history, (Py_ssize_t)(c.history_size * sizeof(double)),
                         c.lost, c.position, c.periods, period, (long long)c.prefed, lost);
}

/* playback_codec_state(handle) -> (state bytes, shelf) or None */
PyObject* t98py_playback_codec_state(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    PyObject* state;
    int shelf = 0;
    (void)self;
    if (!p) return NULL;
    if (!(state = PyBytes_FromStringAndSize(NULL, codec.state_size))) return NULL;
    if (!t98pb_codec_state(p, PyBytes_AsString(state), &shelf)) {
        Py_DECREF(state);
        Py_RETURN_NONE;
    }
    return Py_BuildValue("(Ni)", state, shelf);
}

/* playback_close_codec(handle) */
PyObject* t98py_playback_close_codec(PyObject* self, PyObject* capsule) {
    T98Playback* p = playback_of(capsule);
    (void)self;
    if (!p) return NULL;
    t98pb_close_codec(p);
    Py_RETURN_NONE;
}

/* playback_set_secret(handle, -1/0/1) */
PyObject* t98py_playback_set_secret(PyObject* self, PyObject* args) {
    PyObject* capsule;
    int secret;
    T98Playback* p;
    (void)self;
    if (!PyArg_ParseTuple(args, "Oi", &capsule, &secret) || !(p = playback_of(capsule))) return NULL;
    t98pb_set_secret(p, secret < 0 ? -1 : !!secret);
    Py_RETURN_NONE;
}

/* ---- packet values in C: core.audio.native_playback._reference_packet_values ---------------------------- */

/* playback_packet_setup(VoiceBurstPacket, VOICE_FORMAT_RAW_3600, AMBE2, VOICE_CONTROL_MSG_TYPES) */
PyObject* t98py_playback_packet_setup(PyObject* self, PyObject* args) {
    PyObject *type, *raw, *codec_value, *control;
    (void)self;
    if (!PyArg_ParseTuple(args, "OOOO", &type, &raw, &codec_value, &control)) return NULL;
    if (!PyType_Check(type) || !PyTuple_Check(control)) {
        PyErr_SetString(PyExc_TypeError, "Expected the packet type and the control message types");
        return NULL;
    }
    set_ref(&packet_type, Py_NewRef(type));
    set_ref(&raw_3600, Py_NewRef(raw));
    set_ref(&ambe2_codec, Py_NewRef(codec_value));
    set_ref(&control_types, Py_NewRef(control));
    Py_RETURN_NONE;
}

enum { VALUES_ERROR = -1, VALUES_NONE = 0, VALUES_TAKEN = 1, VALUES_PYTHON = 2 };

typedef struct {
    T98PlaybackPacket q;
    uint8_t soft[36];
    PyObject *payload, *csm;      /* new references when taken (csm NULL = absent / None) */
    int has_soft;
} Values;

/* item of an exact list or tuple (borrowed) */
static PyObject* seq_item(PyObject* sequence, Py_ssize_t i) {
    return PyList_Check(sequence) ? PyList_GetItem(sequence, i) : PyTuple_GetItem(sequence, i);
}

static void values_clear(Values* v) {
    Py_CLEAR(v->payload);
    Py_CLEAR(v->csm);
}

/* x != y as Python's operator (no identity shortcut) */
static int not_equal(PyObject* x, PyObject* y) {
    PyObject* result = PyObject_RichCompare(x, y, Py_NE);
    int truth;
    if (!result) return -1;
    truth = PyObject_IsTrue(result);
    Py_DECREF(result);
    return truth;
}

/* exact dict .get(key) (borrowed or NULL); -1 on error */
static int get(PyObject* dict, const char* key, PyObject** out) {
    *out = PyDict_GetItemString(dict, key);   /* str keys: no lookup errors */
    return 0;
}

/* _soft(quality) -> 1 with v->soft/totals, 0 None, VALUES_PYTHON, -1 error */
static int soft_values(PyObject* quality, Values* v) {
    PyObject *soft, *blocks, *errors, *payload, *item, *c0, *total;
    Py_ssize_t i, count;
    int truth;
    get(quality, "soft_fec", &soft);
    if (!soft) return 0;
    if ((truth = PyObject_IsTrue(soft)) <= 0) return truth;
    if (!PyDict_CheckExact(soft)) return VALUES_PYTHON;
    get(soft, "blocks", &blocks);
    if (!blocks) return 0;                                   /* KeyError */
    if (!PyUnicode_CheckExact(blocks)) return VALUES_PYTHON;
    payload = PyObject_CallMethod((PyObject*)&PyBytes_Type, "fromhex", "O", blocks);
    if (!payload) {
        if (PyErr_ExceptionMatches(PyExc_ValueError)) {
            PyErr_Clear();
            return 0;
        }
        return -1;
    }
    get(soft, "errors", &errors);
    if (!errors) {
        Py_DECREF(payload);
        return 0;
    }
    if (!PyList_CheckExact(errors) && !PyTuple_CheckExact(errors)) {
        Py_DECREF(payload);
        return VALUES_PYTHON;
    }
    count = PySequence_Size(errors);
    for (i = 0; i < count; ++i) {   /* [(int(c0), int(total)) for c0, total in errors]: unpacking first, in order */
        item = seq_item(errors, i);
        if (!PyList_CheckExact(item) && !PyTuple_CheckExact(item)) {
            Py_DECREF(payload);
            return VALUES_PYTHON;
        }
        if (PySequence_Size(item) != 2) {           /* ValueError: None */
            Py_DECREF(payload);
            return 0;
        }
        c0 = seq_item(item, 0);
        total = seq_item(item, 1);
        if (!PyLong_CheckExact(c0) || !PyLong_CheckExact(total)) {
            Py_DECREF(payload);
            return VALUES_PYTHON;
        }
    }
    if (PyBytes_Size(payload) != 36 || count != 4) {
        Py_DECREF(payload);
        return 0;
    }
    memcpy(v->soft, PyBytes_AsString(payload), 36);
    Py_DECREF(payload);
    for (i = 0; i < 4; ++i) {   /* totals within +-2**62, else the packet is not taken */
        int overflow = 0;
        long long value = PyLong_AsLongLongAndOverflow(seq_item(seq_item(errors, i), 1),
                                                       &overflow);
        if (value == -1 && PyErr_Occurred()) return -1;
        if (overflow || value <= -(1LL << 62) || value >= (1LL << 62)) return 3;
        v->q.soft_totals[i] = value;
    }
    v->q.soft = v->soft;
    v->has_soft = 1;
    return 1;
}

/* packet_values(packet) into v: VALUES_TAKEN, VALUES_NONE, VALUES_PYTHON (anything outside the plain types, for
 * the Python reference to decide) or VALUES_ERROR. */
static int packet_values(PyObject* packet, Values* v) {
    PyObject *quality = NULL, *payload = NULL, *format = NULL, *call_stat = NULL;
    PyObject *mode, *missed, *sacch, *codec_value, *value;
    int result = VALUES_ERROR, truth, overflow = 0, soft;
    long long number;
    memset(v, 0, sizeof *v);
    if (!packet_type || (PyObject*)Py_TYPE(packet) != packet_type) return VALUES_PYTHON;
    if (!(quality = PyObject_GetAttrString(packet, "quality"))) return VALUES_ERROR;
    if (quality == Py_None) set_ref(&quality, PyDict_New());
    if (!quality) return VALUES_ERROR;
    if (!PyDict_CheckExact(quality)) {
        result = VALUES_PYTHON;
        goto done;
    }
    if (!(payload = PyObject_GetAttrString(packet, "payload"))) goto done;
    get(quality, "mode", &mode);
    get(quality, "missed", &missed);
    get(quality, "sacch", &sacch);
    if (!(format = PyObject_GetAttrString(packet, "payload_format"))) goto done;
    if ((truth = not_equal(format, raw_3600)) < 0) goto done;
    if (truth || !PyBytes_CheckExact(payload) || PyBytes_Size(payload) != 36) {
        result = VALUES_NONE;
        goto done;
    }
    get(quality, "codec", &codec_value);
    if (codec_value) {
        if ((truth = not_equal(codec_value, ambe2_codec)) < 0) goto done;
        if (truth) {
            result = VALUES_NONE;
            goto done;
        }
    }
    if (mode) {
        if (!PyLong_CheckExact(mode)) {
            result = VALUES_NONE;
            goto done;
        }
        number = PyLong_AsLongLongAndOverflow(mode, &overflow);
        if (number == -1 && PyErr_Occurred()) goto done;
        if (overflow || number <= -(1LL << 31) || number >= (1LL << 31)) {
            result = VALUES_NONE;
            goto done;
        }
        v->q.mode = (int)number;
    } else {
        v->q.mode = 3;
    }
    if (missed && missed != Py_None) {
        if (!PyLong_CheckExact(missed)) {
            result = VALUES_NONE;
            goto done;
        }
        number = PyLong_AsLongLongAndOverflow(missed, &overflow);
        if (number == -1 && PyErr_Occurred()) goto done;
        if (overflow || number < 0 || number >= (1LL << 62)) {
            result = VALUES_NONE;
            goto done;
        }
        v->q.missed_known = 1;
        v->q.missed = (uint64_t)number;
        v->q.pending_missed = number;
    }
    if (sacch && sacch != Py_None && !PyDict_Check(sacch)) {
        result = VALUES_NONE;
        goto done;
    }
    if (!(call_stat = PyObject_GetAttrString(packet, "call_stat"))) goto done;
    if (!PyLong_CheckExact(call_stat)) {
        result = VALUES_NONE;
        goto done;
    }
    number = PyLong_AsLongLongAndOverflow(call_stat, &overflow);
    if (number == -1 && PyErr_Occurred()) goto done;
    if (overflow || number < INT_MIN || number > INT_MAX) {   /* the reference's "i" conversion raises: Python */
        result = VALUES_PYTHON;
        goto done;
    }
    v->q.call_stat = (int)number;
    if ((soft = soft_values(quality, v)) < 0) goto done;
    if (soft == VALUES_PYTHON) {
        result = VALUES_PYTHON;
        goto done;
    }
    if (soft == 3) {
        result = VALUES_NONE;
        goto done;
    }
    /* trusted = (sacch or {}).get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES */
    if (sacch && sacch != Py_None) {
        if (!PyDict_CheckExact(sacch)) {
            result = VALUES_PYTHON;
            goto done;
        }
        get(sacch, "MsgType", &value);
    } else {
        value = NULL;
    }
    if (value) {
        if ((truth = PySequence_Contains(control_types, value)) < 0) goto done;
    } else {
        PyObject* zero = PyLong_FromLong(0);
        if (!zero) goto done;
        truth = PySequence_Contains(control_types, zero);
        Py_DECREF(zero);
        if (truth < 0) goto done;
    }
    v->q.msg_trusted = truth;
    get(quality, "crc_ok", &value);
    if ((v->q.crc = value ? PyObject_IsTrue(value) : 1) < 0) goto done;
    get(quality, "parity_ok", &value);
    if ((v->q.parity = value ? PyObject_IsTrue(value) : 1) < 0) goto done;
    v->q.payload = (const uint8_t*)PyBytes_AsString(payload);
    v->payload = Py_NewRef(payload);
    get(quality, "csm", &value);
    v->csm = value && value != Py_None ? Py_NewRef(value) : NULL;
    result = VALUES_TAKEN;
done:
    Py_XDECREF(quality);
    Py_XDECREF(payload);
    Py_XDECREF(format);
    Py_XDECREF(call_stat);
    return result;
}

/* playback_packet_values(packet) -> the reference's tuple, None, or NotImplemented */
PyObject* t98py_playback_packet_values(PyObject* self, PyObject* packet) {
    Values v;
    PyObject *soft, *totals, *result;
    int code = packet_values(packet, &v);
    (void)self;
    if (code == VALUES_ERROR) return NULL;
    if (code == VALUES_PYTHON) Py_RETURN_NOTIMPLEMENTED;
    if (code == VALUES_NONE) Py_RETURN_NONE;
    if (v.has_soft) {
        soft = PyBytes_FromStringAndSize((const char*)v.soft, 36);
        totals = Py_BuildValue("(LLLL)", v.q.soft_totals[0], v.q.soft_totals[1], v.q.soft_totals[2], v.q.soft_totals[3]);
    } else {
        soft = Py_NewRef(Py_None);
        totals = Py_NewRef(Py_None);
    }
    if (!soft || !totals) {
        Py_XDECREF(soft);
        Py_XDECREF(totals);
        values_clear(&v);
        return NULL;
    }
    result = Py_BuildValue("(OiOOiOOLLNN)", v.payload, v.q.call_stat, v.q.crc ? Py_True : Py_False,
                           v.q.parity ? Py_True : Py_False, v.q.mode, v.q.msg_trusted ? Py_True : Py_False,
                           v.q.missed_known ? Py_True : Py_False, (long long)v.q.missed, (long long)v.q.pending_missed,
                           soft, totals);
    values_clear(&v);
    return result;
}

/* decode of one packet object: 1 (pcm/payloads in *out), 0 not taken by C (NotImplemented / None), -1 error */
static int decode_packet(Bridge* b, PyObject* packet, PyObject* key, PyObject* options, PyObject** out, int* code) {
    Values v;
    T98PlaybackOptions o;
    int overflow = 0;
    long long number;
    *out = NULL;
    if (!PyLong_CheckExact(key)) {
        *code = VALUES_PYTHON;
        return 0;
    }
    number = PyLong_AsLongLongAndOverflow(key, &overflow);
    if (number == -1 && PyErr_Occurred()) return -1;
    if (overflow) {
        *code = VALUES_PYTHON;
        return 0;
    }
    if (!options_of(options, &o)) return -1;
    if ((*code = packet_values(packet, &v)) == VALUES_ERROR) return -1;
    if (*code != VALUES_TAKEN) return 0;
    v.q.key = number;
    *out = decoded(b, &v.q, &o, v.csm);
    values_clear(&v);
    return *out ? 1 : -1;
}

/* playback_decode_packet(handle, packet, key, options) -> (pcm, payloads or None), None (not taken) or
 * NotImplemented (the Python reference decides) */
PyObject* t98py_playback_decode_packet(PyObject* self, PyObject* args) {
    PyObject *capsule, *packet, *key, *options, *out;
    Bridge* b;
    int code;
    (void)self;
    if (!PyArg_ParseTuple(args, "OOOO", &capsule, &packet, &key, &options) || !(b = bridge_of(capsule))) return NULL;
    switch (decode_packet(b, packet, key, options, &out, &code)) {
    case 1: return out;
    case 0:
        if (code == VALUES_NONE) Py_RETURN_NONE;
        Py_RETURN_NOTIMPLEMENTED;
    default: return NULL;
    }
}

/* playback_meta(handle) -> ([crc bools oldest first], csm, updated, revision) */
PyObject* t98py_playback_meta(PyObject* self, PyObject* capsule) {
    Bridge* b = bridge_of(capsule);
    PyObject* list;
    unsigned i;
    (void)self;
    if (!b) return NULL;
    if (!(list = PyList_New(b->crc_count))) return NULL;
    for (i = 0; i < b->crc_count; ++i) PyList_SetItem(list, i, Py_NewRef(b->crc[(b->crc_head + i) % 25] ? Py_True : Py_False));
    return Py_BuildValue("(NOdK)", list, b->csm, b->updated, b->revision);
}

/* ---- the per-frame entry for other native modules -------------------------------------------------------- */
static int frame_decode(PyObject* handle, PyObject* packet, PyObject* key, PyObject* options, int16_t out[640],
                        const char* actions[4], int* count, const char** reason) {
    Bridge* b = bridge_of(handle);
    PyObject *result, *pcm;
    int code;
    if (!b) return -1;
    switch (decode_packet(b, packet, key, options, &result, &code)) {
    case 0: return 0;
    case -1: return -1;
    }
    pcm = PyTuple_GetItem(result, 0);
    memcpy(out, PyByteArray_AsString(pcm), 640 * sizeof(int16_t));
    Py_DECREF(result);
    *count = t98pb_actions(b->p, actions);
    *reason = t98pb_last_reason(b->p);
    return 1;
}

static T98PlaybackFrameApi frame_api = {T98_PLAYBACK_FRAME_API_VERSION, frame_decode};

/* playback_frame_api() -> capsule */
PyObject* t98py_playback_frame_api(PyObject* self, PyObject* unused) {
    (void)self;
    (void)unused;
    return PyCapsule_New(&frame_api, T98_PLAYBACK_FRAME_API, NULL);
}
