/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* _settings_store: the CPython (stable ABI) bridge to key_store.c and settings_store.c. Each function keeps
 * the Python module's arguments, results and ValueError texts, so core.crypto.secret_key and the settings
 * modules call it in place of their reference code. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <errno.h>
#include <string.h>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include "key_store.h"
#include "key_store_cache.h"
#include "settings_json.h"
#include "settings_store.h"
#include "settings_toml.h"

#define DEPTH_LIMIT 400
enum { CONVERTED = 0, USE_REFERENCE = 1, FAILED = 2 };

static PyObject* key_error(int code) {
    PyErr_SetString(PyExc_ValueError, code == T98_KEY_RANGE    ? T98_KEY_RANGE_TEXT
                                      : code == T98_KEY_SYNTAX ? T98_KEY_SYNTAX_TEXT
                                                               : T98_KEY_INVALID_TEXT);
    return NULL;
}

/* isinstance(value, int) and not a bool -> 1 with *out (saturated outside int64), else 0. */
static int integer(PyObject* value, int64_t* out) {
    int overflow = 0;
    long long v;
    if (!PyLong_Check(value) || PyBool_Check(value)) return 0;
    v = PyLong_AsLongLongAndOverflow(value, &overflow);
    if (v == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return 0;
    }
    *out = overflow > 0 ? INT64_MAX : overflow < 0 ? INT64_MIN : (int64_t)v;
    return 1;
}

static PyObject* pack(PyObject* self, PyObject* args, PyObject* kwargs) {
    static char* names[] = {"series", "code", NULL};
    PyObject *series, *code;
    int64_t s, c;
    int32_t key;
    int result;
    (void)self;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "OO", names, &series, &code)) return NULL;
    if (!integer(series, &s) || !integer(code, &c)) return key_error(T98_KEY_RANGE);
    result = t98_key_pack(s, c, &key);
    return result ? key_error(result) : PyLong_FromLong(key);
}

static PyObject* split(PyObject* self, PyObject* value) {
    int64_t key;
    int series, code;
    (void)self;
    if (!integer(value, &key) || t98_key_split(key, &series, &code)) return key_error(T98_KEY_INVALID);
    return Py_BuildValue("(ii)", series, code);
}

static PyObject* parse(PyObject* self, PyObject* args, PyObject* kwargs) {
    static char* names[] = {"value", "allow_packed", NULL};
    PyObject* value;
    int allow_packed = 0, result;
    int64_t number;
    int series, code;
    int32_t key;
    Py_ssize_t length;
    const char* text;
    (void)self;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "O|$p", names, &value, &allow_packed)) return NULL;
    if (PyLong_Check(value)) {   /* an int (bool included, which split refuses) is checked and returned as is */
        if (!integer(value, &number) || t98_key_split(number, &series, &code)) return key_error(T98_KEY_INVALID);
        Py_INCREF(value);
        return value;
    }
    if (!PyUnicode_Check(value)) return key_error(T98_KEY_INVALID);
    text = PyUnicode_AsUTF8AndSize(value, &length);
    if (!text) {   /* lone surrogates: not ASCII digits either way */
        PyErr_Clear();
        return key_error(T98_KEY_SYNTAX);
    }
    result = t98_key_parse(text, (size_t)length, allow_packed, &key);
    return result ? key_error(result) : PyLong_FromLong(key);
}

static PyObject* format(PyObject* self, PyObject* value) {
    int64_t key;
    char text[16];
    size_t length;
    (void)self;
    if (!integer(value, &key) || !(length = t98_key_format(key, text))) return key_error(T98_KEY_INVALID);
    return PyUnicode_FromStringAndSize(text, (Py_ssize_t)length);
}

static PyObject* valid(PyObject* self, PyObject* value) {
    int64_t key;
    int series, code;
    (void)self;
    return PyBool_FromLong(integer(value, &key) && !t98_key_split(key, &series, &code));
}

/* ---- settings JSON: tree <-> Python ---------------------------------------------------------------- */
static PyObject* to_python(const SjValue* v) {
    PyObject *out, *item, *key;
    size_t i;
    switch (v->kind) {
    case SJ_NULL: Py_RETURN_NONE;
    case SJ_TRUE: Py_RETURN_TRUE;
    case SJ_FALSE: Py_RETURN_FALSE;
    case SJ_INT: return v->big ? PyLong_FromString(v->text, NULL, 10) : PyLong_FromLongLong(v->integer);
    case SJ_FLOAT: return PyFloat_FromDouble(v->number);
    case SJ_STRING: return PyUnicode_DecodeUTF8(v->text, (Py_ssize_t)v->length, "surrogatepass");
    case SJ_ARRAY:
        if (!(out = PyList_New((Py_ssize_t)v->count))) return NULL;
        for (i = 0; i < v->count; ++i) {
            if (!(item = to_python(&v->items[i]))) { Py_DECREF(out); return NULL; }
            PyList_SetItem(out, (Py_ssize_t)i, item);
        }
        return out;
    case SJ_OBJECT:
        if (!(out = PyDict_New())) return NULL;
        for (i = 0; i < v->count; ++i) {
            key = PyUnicode_DecodeUTF8(sj_key(&v->members[i]), (Py_ssize_t)v->members[i].key_length, "surrogatepass");
            item = key ? to_python(&v->members[i].value) : NULL;
            if (!item || PyDict_SetItem(out, key, item) < 0) {
                Py_XDECREF(key);
                Py_XDECREF(item);
                Py_DECREF(out);
                return NULL;
            }
            Py_DECREF(key);
            Py_DECREF(item);
        }
        return out;
    default:
        PyErr_SetString(PyExc_ValueError, "Unknown settings value");
        return NULL;
    }
}

/* What json.dumps would write for exactly these built-in types; anything else is left to the reference. */
static int from_python(PyObject* value, SjValue* out, int depth) {
    Py_ssize_t length, i;
    int result;
    *out = sj_null();
    if (depth > DEPTH_LIMIT) return USE_REFERENCE;
    if (value == Py_None) return CONVERTED;
    if (value == Py_True || value == Py_False) {
        *out = sj_bool(value == Py_True);
        return CONVERTED;
    }
    if (PyLong_CheckExact(value)) {
        int overflow = 0;
        const long long small = PyLong_AsLongLongAndOverflow(value, &overflow);
        PyObject* text;
        if (!overflow && !(small == -1 && PyErr_Occurred())) {
            *out = sj_int(small);
            return CONVERTED;
        }
        PyErr_Clear();
        text = PyObject_Str(value);
        const char* digits;
        if (!text) {   /* beyond int max_str_digits: json.dumps raises its own error */
            PyErr_Clear();
            return USE_REFERENCE;
        }
        digits = PyUnicode_AsUTF8AndSize(text, &length);
        result = !digits ? FAILED : sj_int_text(out, digits, (size_t)length) ? (PyErr_NoMemory(), FAILED) : CONVERTED;
        Py_DECREF(text);
        return result;
    }
    if (PyFloat_CheckExact(value)) {
        *out = sj_float(PyFloat_AsDouble(value));
        return CONVERTED;
    }
    if (PyUnicode_CheckExact(value)) {
        const char* text = PyUnicode_AsUTF8AndSize(value, &length);
        if (!text) {   /* lone surrogates: Python's own encoding fails the same way */
            PyErr_Clear();
            return USE_REFERENCE;
        }
        return sj_string(out, text, (size_t)length) ? (PyErr_NoMemory(), FAILED) : CONVERTED;
    }
    if (PyList_CheckExact(value) || PyTuple_CheckExact(value)) {
        const int list = PyList_CheckExact(value);
        length = list ? PyList_Size(value) : PyTuple_Size(value);
        *out = sj_array();
        for (i = 0; i < length; ++i) {
            SjValue item;
            if ((result = from_python(list ? PyList_GetItem(value, i) : PyTuple_GetItem(value, i), &item, depth + 1))) {
                sj_free(out);
                return result;
            }
            if (sj_append(out, item)) { sj_free(out); PyErr_NoMemory(); return FAILED; }
        }
        return CONVERTED;
    }
    if (PyDict_CheckExact(value)) {
        PyObject *key, *item;
        Py_ssize_t position = 0;
        *out = sj_object();
        while (PyDict_Next(value, &position, &key, &item)) {
            const char* name;
            SjValue converted;
            if (!PyUnicode_CheckExact(key)) { sj_free(out); return USE_REFERENCE; }
            if (!(name = PyUnicode_AsUTF8AndSize(key, &length))) { PyErr_Clear(); sj_free(out); return USE_REFERENCE; }
            if ((result = from_python(item, &converted, depth + 1))) { sj_free(out); return result; }
            /* Keys are unique in a dict: append without a lookup. */
            if (sj_push(out, name, (size_t)length, converted)) { sj_free(out); PyErr_NoMemory(); return FAILED; }
        }
        return CONVERTED;
    }
    return USE_REFERENCE;
}

static PyObject* use_reference(void) { Py_RETURN_NOTIMPLEMENTED; }

/* loads_settings(data: bytes) -> the value, or NotImplemented when json.loads must decide. */
static PyObject* loads_settings(PyObject* self, PyObject* data) {
    char* bytes;
    Py_ssize_t length;
    SjValue tree;
    int error;
    PyObject* out;
    (void)self;
    if (PyBytes_AsStringAndSize(data, &bytes, &length) < 0) return NULL;
    Py_BEGIN_ALLOW_THREADS
    error = sj_parse(bytes, (size_t)length, &tree);
    Py_END_ALLOW_THREADS
    if (error == SJ_NOMEM) return PyErr_NoMemory();
    if (error) return use_reference();
    out = to_python(&tree);
    sj_free(&tree);
    return out;
}

/* dumps_settings(value, indent, sort_keys, crlf) -> UTF-8 bytes of json.dumps(value, ensure_ascii=False,
 * indent=indent, sort_keys=sort_keys) (with \r\n line ends when crlf), or NotImplemented. */
static PyObject* dumps_settings(PyObject* self, PyObject* args) {
    PyObject *value, *indent_object, *out;
    int sort_keys, crlf, indent = -1, result;
    SjValue tree;
    SjBuffer text = {0, 0, 0};
    (void)self;
    if (!PyArg_ParseTuple(args, "OOpp", &value, &indent_object, &sort_keys, &crlf)) return NULL;
    if (indent_object != Py_None) {
        if (!PyLong_CheckExact(indent_object) || (indent = (int)PyLong_AsLong(indent_object)) < 0 || indent > 64) {
            PyErr_Clear();
            return use_reference();
        }
    }
    if ((result = from_python(value, &tree, 0)) == FAILED) return NULL;
    if (result == USE_REFERENCE) return use_reference();
    result = sj_write(&tree, indent, sort_keys, crlf, &text);
    sj_free(&tree);
    if (result == SJ_NOMEM) return PyErr_NoMemory();
    if (result) return use_reference();
    out = PyBytes_FromStringAndSize(text.data, (Py_ssize_t)text.length);
    sj_buffer_free(&text);
    return out;
}

/* ---- saving and stamps ----------------------------------------------------------------------------- */
static wchar_t* wide_path(PyObject* path) {
    Py_ssize_t length;
    wchar_t* wide;
    if (!PyUnicode_Check(path)) {
        PyErr_SetString(PyExc_TypeError, "path must be str");
        return NULL;
    }
    if (!(wide = PyUnicode_AsWideCharString(path, &length))) return NULL;
    if ((Py_ssize_t)wcslen(wide) != length) {
        PyMem_Free(wide);
        PyErr_SetString(PyExc_ValueError, "embedded null character in path");
        return NULL;
    }
    return wide;
}

/* errno for a Win32 error as the C runtime sets it for open()/write() (_dosmaperr). */
static int errno_of(unsigned long error) {
    switch (error) {
    case ERROR_FILE_NOT_FOUND: case ERROR_PATH_NOT_FOUND: case ERROR_INVALID_DRIVE: case ERROR_NO_MORE_FILES:
    case ERROR_BAD_NETPATH: case ERROR_BAD_NET_NAME: case ERROR_BAD_PATHNAME: case ERROR_FILENAME_EXCED_RANGE:
        return ENOENT;
    case ERROR_FILE_EXISTS: case ERROR_ALREADY_EXISTS: return EEXIST;
    case ERROR_NOT_ENOUGH_MEMORY: case ERROR_OUTOFMEMORY: return ENOMEM;
    case ERROR_DISK_FULL: return ENOSPC;
    case ERROR_TOO_MANY_OPEN_FILES: return EMFILE;
    default: return t98s_permission_error(error) ? EACCES : EINVAL;
    }
}

/* OSError(errno, strerror, filename): Python picks the subclass (FileNotFoundError, PermissionError, ...) and
 * words it as open() does. Built directly because this module's C runtime (static) has its own errno. */
static PyObject* errno_error(unsigned long error, PyObject* filename) {
    const int code = errno_of(error);
    char text[128];
    PyObject* exception;
    strerror_s(text, sizeof text, code);
    exception = PyObject_CallFunction(PyExc_OSError, "isO", code, text, filename);
    if (exception) {
        PyErr_SetObject((PyObject*)Py_TYPE(exception), exception);
        Py_DECREF(exception);
    }
    return NULL;
}

/* The exception Python raised for the failed step: open()/write() errors as errno with the temporary
 * file's name, os.replace() as the Windows error with both names. */
static PyObject* save_error(T98sResult result, PyObject* temporary, PyObject* path) {
    if (result.stage == T98S_STAGE_WRITE) {
        return errno_error(result.error, temporary);
    }
    return PyErr_SetExcFromWindowsErrWithFilenameObjects(PyExc_OSError, (int)result.error, temporary, path);
}

/* save_settings(path, temporary, data, policy, attempts, delay_ms) */
static PyObject* save_settings(PyObject* self, PyObject* args) {
    PyObject *path, *temporary, *data;
    int policy, attempts, delay_ms;
    wchar_t *wide = NULL, *wide_temporary = NULL;
    char* bytes;
    Py_ssize_t length;
    T98sResult result;
    (void)self;
    if (!PyArg_ParseTuple(args, "UUSiii", &path, &temporary, &data, &policy, &attempts, &delay_ms)) return NULL;
    if (policy < T98S_RETRY_ALL || policy > T98S_RETRY_NONE) {
        PyErr_SetString(PyExc_ValueError, "Unknown save policy");
        return NULL;
    }
    if (PyBytes_AsStringAndSize(data, &bytes, &length) < 0 || !(wide = wide_path(path)) ||
        !(wide_temporary = wide_path(temporary))) {
        PyMem_Free(wide);
        return NULL;
    }
    Py_BEGIN_ALLOW_THREADS
    result = t98s_save(wide, wide_temporary, bytes, (size_t)length, policy, attempts, delay_ms);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    PyMem_Free(wide_temporary);
    if (result.error) return save_error(result, temporary, path);
    Py_RETURN_NONE;
}

/* file_stamp(path) -> (st_size, st_mtime_ns), raising OSError as os.stat does. */
static PyObject* file_stamp(PyObject* self, PyObject* path) {
    wchar_t* wide = wide_path(path);
    int64_t size = 0, mtime = 0;
    unsigned long error;
    (void)self;
    if (!wide) return NULL;
    Py_BEGIN_ALLOW_THREADS
    error = t98s_stamp(wide, &size, &mtime);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    if (error) return PyErr_SetExcFromWindowsErrWithFilenameObject(PyExc_OSError, (int)error, path);
    return Py_BuildValue("(LL)", (long long)size, (long long)mtime);
}

/* ---- recording key cache ------------------------------------------------------------------------- */
#define CACHE_CAPSULE "t98.key_cache"

static void close_cache(PyObject* capsule) { t98_keycache_close((T98KeyCache*)PyCapsule_GetPointer(capsule, CACHE_CAPSULE)); }

static T98KeyCache* cache_of(PyObject* capsule) { return (T98KeyCache*)PyCapsule_GetPointer(capsule, CACHE_CAPSULE); }

/* os.fspath(value) as a wide string; NULL with no exception when it is not a str path (bytes, wrong type). */
static wchar_t* fs_wide(PyObject* value) {
    PyObject* path = PyOS_FSPath(value);
    wchar_t* wide = NULL;
    if (path && PyUnicode_Check(path)) wide = wide_path(path);
    Py_XDECREF(path);
    if (!wide) PyErr_Clear();
    return wide;
}

/* tuple(stamp) as a JSON array; 0 when it cannot be one (then it never equals a file stamp). */
static int stamp_array(PyObject* stamp, SjValue* out) {
    PyObject* items = PySequence_Check(stamp) || PyIter_Check(stamp) ? PySequence_Tuple(stamp) : NULL;
    int result;
    if (!items) {
        PyErr_Clear();
        return 0;
    }
    result = from_python(items, out, 0);
    Py_DECREF(items);
    if (result == FAILED) PyErr_Clear();
    return result == CONVERTED;
}

/* keycache_open(path, directory, records) -> handle */
static PyObject* keycache_open(PyObject* self, PyObject* args) {
    PyObject *path, *directory, *records;
    wchar_t *wide = NULL, *wide_directory = NULL;
    SjValue tree;
    T98KeyCache* cache;
    int result;
    (void)self;
    if (!PyArg_ParseTuple(args, "UUO!", &path, &directory, &PyDict_Type, &records)) return NULL;
    if ((result = from_python(records, &tree, 0)) == FAILED) return NULL;
    if (result == USE_REFERENCE) {
        PyErr_SetString(PyExc_ValueError, "Key cache records are not plain JSON");
        return NULL;
    }
    if (!(wide = wide_path(path)) || !(wide_directory = wide_path(directory))) {
        PyMem_Free(wide);
        sj_free(&tree);
        return NULL;
    }
    cache = t98_keycache_open(wide, wide_directory, tree);
    PyMem_Free(wide);
    PyMem_Free(wide_directory);
    if (!cache) return PyErr_NoMemory();
    return PyCapsule_New(cache, CACHE_CAPSULE, close_cache);
}

/* keycache_open_file(path, directory) -> handle, or NotImplemented when json.loads must read the file */
static PyObject* keycache_open_file(PyObject* self, PyObject* args) {
    PyObject *path, *directory;
    wchar_t *wide = NULL, *wide_directory = NULL;
    T98KeyCache* cache = NULL;
    int status;
    (void)self;
    if (!PyArg_ParseTuple(args, "UU", &path, &directory)) return NULL;
    if (!(wide = wide_path(path)) || !(wide_directory = wide_path(directory))) {
        PyMem_Free(wide);
        return NULL;
    }
    Py_BEGIN_ALLOW_THREADS
    status = t98_keycache_open_file(wide, wide_directory, &cache);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    PyMem_Free(wide_directory);
    if (status == SJ_REFERENCE) return use_reference();
    if (status || !cache) return PyErr_NoMemory();
    return PyCapsule_New(cache, CACHE_CAPSULE, close_cache);
}

/* keycache_lookup(handle, recording, frequency, user_code, stamp, context, metadata_path) -> key or 0 */
static PyObject* keycache_lookup(PyObject* self, PyObject* args) {
    PyObject *capsule, *recording, *frequency, *user_code, *stamp, *context, *metadata;
    T98KeyCache* cache;
    SjValue stamp_value = sj_null(), frequency_value = sj_null(), uc_value = sj_null(), context_value = sj_null();
    wchar_t *wide = NULL, *wide_metadata = NULL;
    int32_t key = 0;
    int ok;
    (void)self;
    if (!PyArg_ParseTuple(args, "OOOOOOO", &capsule, &recording, &frequency, &user_code, &stamp, &context, &metadata) ||
        !(cache = cache_of(capsule)))
        return NULL;
    /* Anything that cannot equal the stored JSON values is a miss, as the reference's comparisons were. */
    ok = stamp != Py_None && stamp_array(stamp, &stamp_value) && (wide = fs_wide(recording)) != NULL &&
         from_python(frequency, &frequency_value, 0) == CONVERTED && from_python(user_code, &uc_value, 0) == CONVERTED &&
         (context == Py_None || (PyDict_Check(context) && from_python(context, &context_value, 0) == CONVERTED));
    if (ok && PyObject_IsTrue(metadata) == 1) ok = (wide_metadata = fs_wide(metadata)) != NULL;
    PyErr_Clear();
    if (ok) {
        Py_BEGIN_ALLOW_THREADS
        key = t98_keycache_lookup(cache, wide, &frequency_value, &uc_value, &stamp_value,
                                  context == Py_None ? NULL : &context_value, wide_metadata);
        Py_END_ALLOW_THREADS
    }
    PyMem_Free(wide);
    PyMem_Free(wide_metadata);
    sj_free(&stamp_value);
    sj_free(&frequency_value);
    sj_free(&uc_value);
    sj_free(&context_value);
    return PyLong_FromLong(key);
}

/* keycache_remember(handle, recording, frequency, user_code, key, stamp, context, metadata_path) -> bool */
static PyObject* keycache_remember(PyObject* self, PyObject* args) {
    PyObject *capsule, *recording, *frequency, *user_code, *key_object, *stamp, *context, *metadata, *parsed;
    T98KeyCache* cache;
    SjValue stamp_value = sj_null(), uc_value = sj_null(), context_value = sj_null();
    wchar_t *wide = NULL, *wide_metadata = NULL;
    int64_t key = 0, freq = 0, uc = 0;
    int ok, saved = 0, series, code;
    (void)self;
    if (!PyArg_ParseTuple(args, "OOOOOOOO", &capsule, &recording, &frequency, &user_code, &key_object, &stamp, &context,
                          &metadata) ||
        !(cache = cache_of(capsule)))
        return NULL;
    /* key = parse_secret_key(key) (ValueError -> False) */
    {
        PyObject* call = PyTuple_Pack(1, key_object);
        parsed = call ? parse(self, call, NULL) : NULL;
        Py_XDECREF(call);
    }
    if (!parsed) {
        if (!PyErr_ExceptionMatches(PyExc_ValueError)) return NULL;
        PyErr_Clear();
        Py_RETURN_FALSE;
    }
    ok = integer(parsed, &key) && !t98_key_split(key, &series, &code);
    Py_DECREF(parsed);
    ok = ok && key && stamp != Py_None && stamp_array(stamp, &stamp_value) && (wide = fs_wide(recording)) != NULL;
    if (ok && context != Py_None && !PyDict_Check(context)) {
        /* The reference called context.get once the recording matched: the same AttributeError then. */
        int64_t size, mtime;
        SjValue actual = sj_array();
        const int same = !t98s_stamp(wide, &size, &mtime) && !sj_append(&actual, sj_int(size)) &&
                         !sj_append(&actual, sj_int(mtime)) && sj_equal(&actual, &stamp_value);
        sj_free(&actual);
        if (same) {
            PyObject* get = PyObject_GetAttrString(context, "get");
            if (!get) {
                PyMem_Free(wide);
                sj_free(&stamp_value);
                return NULL;
            }
            Py_DECREF(get);
        }
        ok = 0;
    }
    ok = ok && PyLong_CheckExact(frequency) && integer(frequency, &freq) && freq > 0 && freq < INT64_MAX;
    ok = ok && (user_code == Py_None || (PyLong_CheckExact(user_code) && integer(user_code, &uc) && uc >= 0 && uc <= 511));
    ok = ok && from_python(user_code, &uc_value, 0) == CONVERTED &&
         (context == Py_None || from_python(context, &context_value, 0) == CONVERTED);
    if (ok && PyObject_IsTrue(metadata) == 1) ok = (wide_metadata = fs_wide(metadata)) != NULL;
    PyErr_Clear();
    if (ok) {
        Py_BEGIN_ALLOW_THREADS
        saved = t98_keycache_remember(cache, wide, freq, &uc_value, (int32_t)key, &stamp_value,
                                      context == Py_None ? NULL : &context_value, wide_metadata);
        Py_END_ALLOW_THREADS
    }
    PyMem_Free(wide);
    PyMem_Free(wide_metadata);
    sj_free(&stamp_value);
    sj_free(&uc_value);
    sj_free(&context_value);
    return PyBool_FromLong(saved);
}

/* ---- profile TOML ----------------------------------------------------------------------------------- */
/* [(section, key, value or None)] -> edits pointing into the str objects (kept alive by the list).
 * USE_REFERENCE for anything the C editor cannot take as is (NUL, lone surrogates, odd shapes). */
static int toml_edits(PyObject* list, T98TomlEdit** out, Py_ssize_t* count) {
    Py_ssize_t i, n;
    if (!PyList_CheckExact(list)) return USE_REFERENCE;
    n = PyList_Size(list);
    if (!(*out = (T98TomlEdit*)PyMem_Malloc(((size_t)n + 1) * sizeof(T98TomlEdit)))) {
        PyErr_NoMemory();
        return FAILED;
    }
    for (i = 0; i < n; ++i) {
        PyObject* edit = PyList_GetItem(list, i);
        const char* parts[3] = {NULL, NULL, NULL};
        int k;
        if (!PyTuple_CheckExact(edit) || PyTuple_Size(edit) != 3) goto reference;
        for (k = 0; k < 3; ++k) {
            PyObject* item = PyTuple_GetItem(edit, k);
            Py_ssize_t length;
            if (k == 2 && item == Py_None) continue;
            if (!PyUnicode_CheckExact(item) || !(parts[k] = PyUnicode_AsUTF8AndSize(item, &length)) ||
                (Py_ssize_t)strlen(parts[k]) != length)
                goto reference;
        }
        (*out)[i].section = parts[0];
        (*out)[i].key = parts[1];
        (*out)[i].value = parts[2];
    }
    *count = n;
    return CONVERTED;
reference:
    PyErr_Clear();
    PyMem_Free(*out);
    *out = NULL;
    return USE_REFERENCE;
}

/* set_toml_text(text, edits) -> the edited text, or NotImplemented. */
static PyObject* set_toml_text(PyObject* self, PyObject* args) {
    PyObject *text, *list, *out;
    T98TomlEdit* edits = NULL;
    Py_ssize_t count = 0, length;
    const char* data;
    SjBuffer edited = {0, 0, 0};
    int result;
    (void)self;
    if (!PyArg_ParseTuple(args, "UO", &text, &list)) return NULL;
    if (!(data = PyUnicode_AsUTF8AndSize(text, &length))) {
        PyErr_Clear();
        return use_reference();
    }
    if ((result = toml_edits(list, &edits, &count)) == FAILED) return NULL;
    if (result == USE_REFERENCE) return use_reference();
    result = t98_toml_set(data, (size_t)length, edits, (size_t)count, &edited);
    PyMem_Free(edits);
    if (result) {
        sj_buffer_free(&edited);
        return PyErr_NoMemory();
    }
    out = PyUnicode_DecodeUTF8(edited.data, (Py_ssize_t)edited.length, "strict");
    sj_buffer_free(&edited);
    return out;
}

/* edit_toml_file(path, edits, crlf) -> None, or NotImplemented (not UTF-8 / odd edits); OSError as open() */
static PyObject* edit_toml_file(PyObject* self, PyObject* args) {
    PyObject *path, *list;
    T98TomlEdit* edits = NULL;
    Py_ssize_t count = 0;
    wchar_t* wide;
    int crlf, result, stage = 0;
    long error;
    (void)self;
    if (!PyArg_ParseTuple(args, "UOp", &path, &list, &crlf)) return NULL;
    if ((result = toml_edits(list, &edits, &count)) == FAILED) return NULL;
    if (result == USE_REFERENCE) return use_reference();
    if (!(wide = wide_path(path))) {
        PyMem_Free(edits);
        return NULL;
    }
    Py_BEGIN_ALLOW_THREADS
    error = t98_toml_edit_file(wide, edits, (size_t)count, crlf, &stage);
    Py_END_ALLOW_THREADS
    PyMem_Free(wide);
    PyMem_Free(edits);
    if (error == -1) return use_reference();
    if (error) {
        return errno_error((unsigned long)error, path);
    }
    Py_RETURN_NONE;
}

static PyObject* abi(PyObject* self, PyObject* unused) {
    (void)self;
    (void)unused;
    return PyLong_FromLong(1);
}

PyObject* t98py_load_recording_index(PyObject*, PyObject*);   /* index_codec_py.c */
PyObject* t98py_encode_recording_index(PyObject*, PyObject*);
PyObject* t98py_maps_new(PyObject*, PyObject*);   /* index_maps_py.c */
PyObject* t98py_maps_len(PyObject*, PyObject*);
PyObject* t98py_maps_keys(PyObject*, PyObject*);
PyObject* t98py_maps_get(PyObject*, PyObject*);
PyObject* t98py_maps_lookup(PyObject*, PyObject*);
PyObject* t98py_maps_put(PyObject*, PyObject*);
PyObject* t98py_maps_clear(PyObject*, PyObject*);
PyObject* t98py_maps_fill(PyObject*, PyObject*);
PyObject* t98py_maps_prune(PyObject*, PyObject*);
PyObject* t98py_maps_pool(PyObject*, PyObject*);
PyObject* t98py_maps_load(PyObject*, PyObject*);
PyObject* t98py_maps_encode(PyObject*, PyObject*);
PyObject* t98py_maps_memory(PyObject*, PyObject*);
PyObject* t98py_scan_directory(PyObject*, PyObject*);   /* scan_codec_py.c */
PyObject* t98py_raw_index_new(PyObject*, PyObject*);   /* raw_index_py.c */
PyObject* t98py_raw_index_get(PyObject*, PyObject*);
PyObject* t98py_raw_index_len(PyObject*, PyObject*);
PyObject* t98py_raw_index_items(PyObject*, PyObject*);
PyObject* t98py_raw_index_memory(PyObject*, PyObject*);
PyObject* t98py_edu_store_new(PyObject*, PyObject*);   /* edu_store_py.c */
PyObject* t98py_edu_store_scan(PyObject*, PyObject*);
PyObject* t98py_edu_store_get(PyObject*, PyObject*);
PyObject* t98py_edu_store_items(PyObject*, PyObject*);
PyObject* t98py_edu_store_version(PyObject*, PyObject*);
PyObject* t98py_edu_store_days(PyObject*, PyObject*);
PyObject* t98py_edu_store_drop(PyObject*, PyObject*);
PyObject* t98py_edu_store_memory(PyObject*, PyObject*);
PyObject* t98py_joined_files(PyObject*, PyObject*);
PyObject* t98py_edu_day_part(PyObject*, PyObject*);
PyObject* t98py_edu_flat(PyObject*, PyObject*);
PyObject* t98py_raw_inventory(PyObject*, PyObject*);

static PyMethodDef methods[] = {
    {"pack_secret_key", (PyCFunction)(void (*)(void))pack, METH_VARARGS | METH_KEYWORDS, "Series and code into one key."},
    {"split_secret_key", split, METH_O, "A key into (series, code)."},
    {"parse_secret_key", (PyCFunction)(void (*)(void))parse, METH_VARARGS | METH_KEYWORDS, "A key from text or an int."},
    {"format_secret_key", format, METH_O, "A key as series-code text."},
    {"valid_secret_key", valid, METH_O, "Whether the value is a valid key."},
    {"loads_settings", loads_settings, METH_O, "A settings file's JSON value, or NotImplemented for json.loads."},
    {"dumps_settings", dumps_settings, METH_VARARGS, "json.dumps bytes (indent, sort_keys, crlf), or NotImplemented."},
    {"save_settings", save_settings, METH_VARARGS, "Write a temporary file and replace the target (retry policy)."},
    {"file_stamp", file_stamp, METH_O, "(st_size, st_mtime_ns) of a file."},
    {"set_toml_text", set_toml_text, METH_VARARGS, "Profile text with [section] key = value edits, or NotImplemented."},
    {"edit_toml_file", edit_toml_file, METH_VARARGS, "Apply [section] key = value edits to a profile file."},
    {"load_recording_index", t98py_load_recording_index, METH_VARARGS, "RecordingIndex maps read from its file."},
    {"encode_recording_index", t98py_encode_recording_index, METH_VARARGS, "RecordingIndex maps as the file's bytes."},
    {"maps_new", t98py_maps_new, METH_O, "RecordingIndex maps owned in C."},
    {"maps_len", t98py_maps_len, METH_VARARGS, "Entries of one table."},
    {"maps_keys", t98py_maps_keys, METH_VARARGS, "Keys of one table in insertion order."},
    {"maps_get", t98py_maps_get, METH_VARARGS, "One value as the dict held it, or None."},
    {"maps_lookup", t98py_maps_lookup, METH_VARARGS, "value[1] when value[0] == stamp, else None."},
    {"maps_put", t98py_maps_put, METH_VARARGS, "Store a value; True when it changed."},
    {"maps_clear", t98py_maps_clear, METH_O, "Empty both tables."},
    {"maps_fill", t98py_maps_fill, METH_VARARGS, "Both tables from dicts."},
    {"maps_prune", t98py_maps_prune, METH_VARARGS, "Remove the bases not in keep."},
    {"maps_pool", t98py_maps_pool, METH_VARARGS, "pool_candidates' (freq, uc) map."},
    {"maps_load", t98py_maps_load, METH_VARARGS, "The index file read into the tables."},
    {"maps_encode", t98py_maps_encode, METH_VARARGS, "The index file's bytes from the tables."},
    {"maps_memory", t98py_maps_memory, METH_O, "Bytes held by the tables."},
    {"raw_index_new", t98py_raw_index_new, METH_O, "RecordingIndex's RAW inventory held in C, or NotImplemented."},
    {"raw_index_get", t98py_raw_index_get, METH_VARARGS, "The path of a base, or None."},
    {"raw_index_len", t98py_raw_index_len, METH_O, "Number of bases."},
    {"raw_index_items", t98py_raw_index_items, METH_O, "([base, ...], [path, ...]) in the dict's order."},
    {"raw_index_memory", t98py_raw_index_memory, METH_O, "Bytes held by the index."},
    {"edu_store_new", t98py_edu_store_new, METH_NOARGS, "RecordingIndex's EDU location map held in C."},
    {"edu_store_scan", t98py_edu_store_scan, METH_VARARGS, "List one day folder into the store: (entries, subfolders, error) or NotImplemented."},
    {"edu_store_get", t98py_edu_store_get, METH_VARARGS, "(path, size, mtime_ns), None, or False without the day's table."},
    {"edu_store_items", t98py_edu_store_items, METH_VARARGS, "One day's table as a dict."},
    {"edu_store_version", t98py_edu_store_version, METH_VARARGS, "The day's table version, or None."},
    {"edu_store_days", t98py_edu_store_days, METH_O, "Days that have a table."},
    {"edu_store_drop", t98py_edu_store_drop, METH_VARARGS, "Drop those days' tables."},
    {"edu_store_memory", t98py_edu_store_memory, METH_O, "Bytes held by the store."},
    {"scan_directory", t98py_scan_directory, METH_VARARGS, "(files, directory names, error) of one folder, or NotImplemented."},
    {"joined_files", t98py_joined_files, METH_VARARGS, "[(joined path, size, mtime_ns)] of a folder listing."},
    {"edu_day_part", t98py_edu_day_part, METH_VARARGS, "The .jsonl map of one day folder, or NotImplemented."},
    {"edu_flat", t98py_edu_flat, METH_VARARGS, "The flat .jsonl map of the EDU root."},
    {"raw_inventory", t98py_raw_inventory, METH_O, "{base: path} of RAW paths."},
    {"keycache_open", keycache_open, METH_VARARGS, "A recording key cache over its loaded records."},
    {"keycache_open_file", keycache_open_file, METH_VARARGS, "A recording key cache read from its file."},
    {"keycache_lookup", keycache_lookup, METH_VARARGS, "The cached key for an unchanged recording, or 0."},
    {"keycache_remember", keycache_remember, METH_VARARGS, "Store a verified key; True when saved."},
    {"abi", abi, METH_NOARGS, "Settings store ABI version."},
    {NULL, NULL, 0, NULL}};

static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_settings_store", NULL, -1, methods, NULL, NULL, NULL, NULL};

PyMODINIT_FUNC PyInit__settings_store(void) { return PyModule_Create(&module); }

/* ---- shared with the bridge's other files (settings_store_py.h) ---------------------------------- */
PyObject* t98py_to_python(const SjValue* value) { return to_python(value); }
int t98py_from_python(PyObject* value, SjValue* out) { return from_python(value, out, 0); }
wchar_t* t98py_wide_path(PyObject* path) { return wide_path(path); }
PyObject* t98py_not_implemented(void) { return use_reference(); }
