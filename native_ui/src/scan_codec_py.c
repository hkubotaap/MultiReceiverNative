/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Recording folder inventories built as Python objects in C (app/recording_scan.py, app/recording_index.py).
 *
 * The listing rules are those of the native snapshot in recording_scan.c (listening_dsp_scan_directory):
 * "." / ".." skipped, directories kept whatever their name, files only when the name ends with ext (case
 * sensitive), a reparse point or device anywhere hands the folder back to os.scandir (NotImplemented), and an
 * empty folder reports no error. Names become str directly from the UTF-16 entry, as scandir does, and the
 * times are st_mtime_ns of the directory entry. The builders then make the lists and maps the Python code made
 * per entry (paths joined like recording_scan.join_name, the day map of RecordingIndex.scan_edu, the RAW
 * inventory of set_raw_files). */
#include "settings_store_py.h"
#include <string.h>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

#define EPOCH_TICKS 116444736000000000LL

static PyObject* entry_tuple(PyObject* name, const WIN32_FIND_DATAW* item) {
    const long long size = ((long long)item->nFileSizeHigh << 32) | item->nFileSizeLow;
    const long long ticks = ((long long)item->ftLastWriteTime.dwHighDateTime << 32) | item->ftLastWriteTime.dwLowDateTime;
    return Py_BuildValue("(OLL)", name, size, (ticks - EPOCH_TICKS) * 100);
}

/* scan_directory(path, ext) -> (files [(name, size, mtime_ns)], directory names, error) or NotImplemented */
PyObject* t98py_scan_directory(PyObject* self, PyObject* args) {
    PyObject *path, *ext_object, *files = NULL, *dirs = NULL, *out = NULL;
    wchar_t *wide, *pattern, *ext = NULL;
    Py_ssize_t ext_length;
    size_t n;
    WIN32_FIND_DATAW item;
    HANDLE find;
    DWORD failure = 0;
    int fallback = 0;
    (void)self;
    if (!PyArg_ParseTuple(args, "UU", &path, &ext_object)) return NULL;
    if (!(wide = t98py_wide_path(path))) return NULL;
    if (!(ext = PyUnicode_AsWideCharString(ext_object, &ext_length))) {
        PyMem_Free(wide);
        return NULL;
    }
    n = wcslen(wide);
    if (!n || (Py_ssize_t)wcslen(ext) != ext_length || !(pattern = (wchar_t*)PyMem_Malloc((n + 3) * sizeof(wchar_t)))) {
        PyMem_Free(wide);
        PyMem_Free(ext);
        return n ? PyErr_NoMemory() : t98py_not_implemented();
    }
    memcpy(pattern, wide, n * sizeof(wchar_t));
    if (wide[n - 1] != L'\\' && wide[n - 1] != L'/') pattern[n++] = L'\\';
    pattern[n++] = L'*';
    pattern[n] = 0;
    if (!(files = PyList_New(0)) || !(dirs = PyList_New(0))) goto done;
    Py_BEGIN_ALLOW_THREADS
    find = FindFirstFileExW(pattern, FindExInfoBasic, &item, FindExSearchNameMatch, NULL, FIND_FIRST_EX_LARGE_FETCH);
    if (find == INVALID_HANDLE_VALUE) {
        failure = GetLastError();
        if (failure == ERROR_FILE_NOT_FOUND) {
            const DWORD attributes = GetFileAttributesW(wide);
            if (attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_DIRECTORY)) failure = 0;
        }
    }
    Py_END_ALLOW_THREADS
    if (find != INVALID_HANDLE_VALUE) {
        do {
            const size_t length = wcslen(item.cFileName);
            PyObject* name;
            int directory, error;
            if (!wcscmp(item.cFileName, L".") || !wcscmp(item.cFileName, L"..")) continue;
            if (item.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) {
                fallback = 1;
                break;
            }
            directory = !!(item.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY);
            if (!directory && ((size_t)ext_length > length || wmemcmp(item.cFileName + length - ext_length, ext, ext_length)))
                continue;
            if (!(name = PyUnicode_FromWideChar(item.cFileName, (Py_ssize_t)length))) {
                failure = (DWORD)-1;
                break;
            }
            if (directory) {
                error = PyList_Append(dirs, name);
            } else {
                PyObject* row = entry_tuple(name, &item);
                error = !row || PyList_Append(files, row) < 0;
                Py_XDECREF(row);
            }
            Py_DECREF(name);
            if (error) {
                failure = (DWORD)-1;
                break;
            }
        } while (FindNextFileW(find, &item));
        if (!fallback && failure != (DWORD)-1) {
            failure = GetLastError();
            if (failure == ERROR_NO_MORE_FILES) failure = 0;
        }
        FindClose(find);
    }
    if (failure == (DWORD)-1) goto done;   /* a Python error is set */
    out = fallback ? t98py_not_implemented() : Py_BuildValue("(OOk)", files, dirs, (unsigned long)failure);
done:
    Py_XDECREF(files);
    Py_XDECREF(dirs);
    PyMem_Free(pattern);
    PyMem_Free(wide);
    PyMem_Free(ext);
    return out;
}

/* recording_scan.join_name(folder, name) */
static PyObject* join(PyObject* folder, PyObject* separator, PyObject* name) {
    const Py_ssize_t n = PyUnicode_GetLength(folder);
    const Py_UCS4 last = n > 0 ? PyUnicode_ReadChar(folder, n - 1) : 0;
    PyObject *head, *out;
    if (n > 0 && (last == '\\' || last == '/')) return PyUnicode_Concat(folder, name);
    if (!(head = PyUnicode_Concat(folder, separator))) return NULL;
    out = PyUnicode_Concat(head, name);
    Py_DECREF(head);
    return out;
}

/* joined_files(folder, separator, files) -> [(join_name(folder, name), size, mtime_ns)] */
PyObject* t98py_joined_files(PyObject* self, PyObject* args) {
    PyObject *folder, *separator, *files, *out;
    Py_ssize_t i, n;
    (void)self;
    if (!PyArg_ParseTuple(args, "UUO!", &folder, &separator, &PyList_Type, &files)) return NULL;
    n = PyList_Size(files);
    if (!(out = PyList_New(n))) return NULL;
    for (i = 0; i < n; ++i) {
        PyObject *row = PyList_GetItem(files, i), *path, *joined;
        if (!PyTuple_CheckExact(row) || PyTuple_Size(row) != 3 || !PyUnicode_Check(PyTuple_GetItem(row, 0))) {
            Py_DECREF(out);
            return t98py_not_implemented();
        }
        if (!(path = join(folder, separator, PyTuple_GetItem(row, 0)))) {
            Py_DECREF(out);
            return NULL;
        }
        joined = PyTuple_Pack(3, path, PyTuple_GetItem(row, 1), PyTuple_GetItem(row, 2));
        Py_DECREF(path);
        if (!joined) {
            Py_DECREF(out);
            return NULL;
        }
        PyList_SetItem(out, i, joined);
    }
    return out;
}

/* The day folder "yyyy-MM-dd" of a name whose first 8 characters are ASCII digits (recording_scan.day_folder);
 * 0 none, 1 day in out[11], -1 when the first 8 characters are not all ASCII (str.isdigit decides). */
static int day_of(const char* name, Py_ssize_t length, char out[11]) {
    Py_ssize_t i;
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

/* edu_day_part(folder, separator, day, files) -> {base: (path, size, mtime_ns)} for the .jsonl files whose
 * base belongs to day, or NotImplemented (a name day_folder would judge with Unicode digits). */
PyObject* t98py_edu_day_part(PyObject* self, PyObject* args) {
    PyObject *folder, *separator, *files, *part;
    const char* day;
    Py_ssize_t i, n;
    (void)self;
    if (!PyArg_ParseTuple(args, "UUsO!", &folder, &separator, &day, &PyList_Type, &files)) return NULL;
    if (!(part = PyDict_New())) return NULL;
    n = PyList_Size(files);
    for (i = 0; i < n; ++i) {
        PyObject *row = PyList_GetItem(files, i), *name, *base, *path, *value;
        const char* text;
        Py_ssize_t length;
        char found[11];
        int kind;
        if (!PyTuple_CheckExact(row) || PyTuple_Size(row) != 3 || !PyUnicode_Check(name = PyTuple_GetItem(row, 0)))
            goto reference;
        if (!(text = PyUnicode_AsUTF8AndSize(name, &length))) {   /* lone surrogates */
            PyErr_Clear();
            goto reference;
        }
        if ((kind = day_of(text, length - 6, found)) < 0) goto reference;
        if (!kind || strcmp(found, day)) continue;
        /* base = name[:-6] (the names end with ".jsonl") */
        if (!(base = PyUnicode_Substring(name, 0, PyUnicode_GetLength(name) - 6))) goto failed;
        path = join(folder, separator, name);
        value = path ? PyTuple_Pack(3, path, PyTuple_GetItem(row, 1), PyTuple_GetItem(row, 2)) : NULL;
        Py_XDECREF(path);
        if (!value || PyDict_SetItem(part, base, value) < 0) {
            Py_XDECREF(value);
            Py_DECREF(base);
            goto failed;
        }
        Py_DECREF(value);
        Py_DECREF(base);
    }
    return part;
reference:
    Py_DECREF(part);
    return t98py_not_implemented();
failed:
    Py_DECREF(part);
    return NULL;
}

/* edu_flat(folder, separator, files) -> {name[:-6]: (join_name(folder, name), size, mtime_ns)} (_edu_top) */
PyObject* t98py_edu_flat(PyObject* self, PyObject* args) {
    PyObject *folder, *separator, *files, *flat;
    Py_ssize_t i, n;
    (void)self;
    if (!PyArg_ParseTuple(args, "UUO!", &folder, &separator, &PyList_Type, &files)) return NULL;
    if (!(flat = PyDict_New())) return NULL;
    n = PyList_Size(files);
    for (i = 0; i < n; ++i) {
        PyObject *row = PyList_GetItem(files, i), *name, *key, *path, *value;
        if (!PyTuple_CheckExact(row) || PyTuple_Size(row) != 3 || !PyUnicode_Check(name = PyTuple_GetItem(row, 0))) {
            Py_DECREF(flat);
            return t98py_not_implemented();
        }
        key = PyUnicode_Substring(name, 0, PyUnicode_GetLength(name) - 6);
        path = key ? join(folder, separator, name) : NULL;
        value = path ? PyTuple_Pack(3, path, PyTuple_GetItem(row, 1), PyTuple_GetItem(row, 2)) : NULL;
        if (!value || PyDict_SetItem(flat, key, value) < 0) {
            Py_XDECREF(key);
            Py_XDECREF(path);
            Py_XDECREF(value);
            Py_DECREF(flat);
            return NULL;
        }
        Py_DECREF(key);
        Py_DECREF(path);
        Py_DECREF(value);
    }
    return flat;
}

/* raw_inventory(paths) -> {recording_index._base_of(path): path} */
PyObject* t98py_raw_inventory(PyObject* self, PyObject* paths) {
    PyObject *inventory, *iterator, *path;
    (void)self;
    if (!(iterator = PyObject_GetIter(paths))) return NULL;
    if (!(inventory = PyDict_New())) {
        Py_DECREF(iterator);
        return NULL;
    }
    while ((path = PyIter_Next(iterator))) {
        Py_ssize_t length, start, dot, slash;
        PyObject* base;
        if (!PyUnicode_Check(path)) {
            Py_DECREF(path);
            Py_DECREF(iterator);
            Py_DECREF(inventory);
            return t98py_not_implemented();
        }
        /* name = path after the last separator; base = the head before its last "." when not empty */
        length = PyUnicode_GetLength(path);
        start = PyUnicode_FindChar(path, '\\', 0, length, -1);
        slash = PyUnicode_FindChar(path, '/', 0, length, -1);
        start = (start > slash ? start : slash) + 1;
        dot = PyUnicode_FindChar(path, '.', start, length, -1);
        base = dot > start ? PyUnicode_Substring(path, start, dot) : PyUnicode_Substring(path, start, length);
        if (!base || PyDict_SetItem(inventory, base, path) < 0) {
            Py_XDECREF(base);
            Py_DECREF(path);
            Py_DECREF(iterator);
            Py_DECREF(inventory);
            return NULL;
        }
        Py_DECREF(base);
        Py_DECREF(path);
    }
    Py_DECREF(iterator);
    if (PyErr_Occurred()) {
        Py_DECREF(inventory);
        return NULL;
    }
    return inventory;
}
